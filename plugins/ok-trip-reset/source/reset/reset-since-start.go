// Reset the ICAS3 TripComputer Since start statistics from the AGL shell.
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"os"
	"os/exec"
	"os/signal"
	"regexp"
	"strconv"
	"strings"
	"syscall"
	"time"
)

const rsiSend = "/lge/app_ro/bin/rsi-send"
const uuidPattern = "[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"

var resetID = regexp.MustCompile("^" + uuidPattern + "$")
var resetPath = regexp.MustCompile("(?i)^/tripcomputer/resets/" + uuidPattern + "/?$")

type rsiRequest func(method, path string, payload ...string) (json.RawMessage, error)

type iidSelection struct {
	period, content, view string
}

func (s iidSelection) String() string {
	return strings.Join([]string{s.period, s.content, s.view}, " ")
}

func (s iidSelection) resetPeriods() (string, string, bool) {
	if s.content != "1" || (s.view != "0" && s.view != "1" && s.view != "3" && s.view != "4") {
		return "", "", false
	}
	switch s.period {
	case "0":
		return "resetShort", "statShort", true
	case "1":
		return "resetLong", "statLong", true
	}
	return "", "", false
}

func readIIDSelection(parent context.Context) (iidSelection, error) {
	ctx, cancel := context.WithTimeout(parent, 3*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, "/bin/sh", "/data/qnx-splash/scripts/ivi-run.sh", "/bin/sh", "-s")
	cmd.WaitDelay = time.Second
	cmd.Stdin = strings.NewReader("/bin/curl -g -fsS --noproxy '*' --max-time 2 'http://[::1]:49590/persistence/dataSets/?functionDomain=HMIC&$fields=name,persistenceValue'\n")
	output, err := cmd.Output()
	if err != nil {
		return iidSelection{}, fmt.Errorf("read IID selection: %w", err)
	}
	return parseIIDSelection(output)
}

func parseIIDSelection(output []byte) (iidSelection, error) {
	data, err := parseReply("get", output)
	if err != nil {
		return iidSelection{}, err
	}
	var items []struct {
		Name, PersistenceValue string
	}
	if err := json.Unmarshal(data, &items); err != nil {
		return iidSelection{}, err
	}
	var selection iidSelection
	fields := map[string]*string{
		"PERSISTENCE_CLUSTER_FAHRDATEN_PERIOD_INDEX":   &selection.period,
		"PERSISTENCE_CLUSTER_RIGHT_TEIL_CONTENT_INDEX": &selection.content,
		"PERSISTENCE_CLUSTER_ANZEIGE_INDEX":            &selection.view,
	}
	for _, item := range items {
		dst, ok := fields[item.Name]
		if !ok {
			continue
		}
		if *dst != "" || len(item.PersistenceValue) != 1 || item.PersistenceValue[0] < '0' || item.PersistenceValue[0] > '9' {
			return iidSelection{}, fmt.Errorf("invalid or duplicate IID field %s", item.Name)
		}
		*dst = item.PersistenceValue
	}
	for name, value := range fields {
		if *value == "" {
			return iidSelection{}, fmt.Errorf("missing IID field %s", name)
		}
	}
	return selection, nil
}

func confirmIID(expected iidSelection, read func() (iidSelection, error)) error {
	current, err := read()
	if err != nil {
		return err
	}
	if current != expected {
		return fmt.Errorf("IID selection changed (period/content/view: %s -> %s)", expected, current)
	}
	return nil
}

func rsiClient(parent context.Context, port int) rsiRequest {
	return func(method, path string, payload ...string) (json.RawMessage, error) {
		ctx, cancel := context.WithTimeout(parent, 4*time.Second)
		defer cancel()
		args := []string{"--pretty"}
		if port != 0 {
			args = append(args, "-h", "localhost", "-p", strconv.Itoa(port))
		}
		args = append(append(args, method, path), payload...)
		cmd := exec.CommandContext(ctx, rsiSend, args...)
		cmd.WaitDelay = time.Second
		output, err := cmd.Output()
		if ctx.Err() != nil {
			return nil, ctx.Err()
		}
		if err != nil {
			if exit, ok := err.(*exec.ExitError); ok {
				return nil, fmt.Errorf("rsi-send: %w, %s", err, bytes.TrimSpace(exit.Stderr))
			}
			return nil, err
		}
		return parseReply(method, output)
	}
}

func parseReply(method string, output []byte) (json.RawMessage, error) {
	body := bytes.TrimSpace(output)
	if bytes.HasPrefix(body, []byte("status:")) {
		header, rest, _ := bytes.Cut(body, []byte("\n"))
		code, err := strconv.Atoi(strings.TrimSpace(string(header[len("status:"):])))
		if err != nil || code < 200 || code > 299 {
			return nil, fmt.Errorf("RSI rejected request (%s)", header)
		}
		body = bytes.TrimSpace(rest)
		if method == "post" && len(body) == 0 {
			return nil, nil
		}
	}
	var reply struct {
		Status string
		Data   json.RawMessage
	}
	if err := json.Unmarshal(body, &reply); err != nil {
		return nil, fmt.Errorf("invalid RSI reply: %w", err)
	}
	if reply.Status != "ok" {
		return nil, fmt.Errorf("RSI reply status %q", reply.Status)
	}
	return reply.Data, nil
}

type periodObject struct {
	Period, ID, URI, RestrictionReason string
	Distance                           json.RawMessage
}

func findPeriod(request rsiRequest, path, period string) (periodObject, error) {
	data, err := request("get", path)
	if err != nil {
		return periodObject{}, err
	}
	var items []periodObject
	if err := json.Unmarshal(data, &items); err != nil {
		return periodObject{}, fmt.Errorf("invalid collection at %s: %w", path, err)
	}
	var match periodObject
	count := 0
	for _, item := range items {
		if item.Period == period {
			match = item
			count++
		}
	}
	if count != 1 {
		return periodObject{}, fmt.Errorf("expected one %s object at %s, found %d", period, path, count)
	}
	return match, nil
}

func findReset(request rsiRequest, resetPeriod string) (root, uri string, err error) {
	for _, root = range []string{"/TripComputer", "/tripcomputer"} {
		path := root + "/resets/"
		var item periodObject
		item, err = findPeriod(request, path, resetPeriod)
		if err != nil {
			continue
		}
		if item.RestrictionReason != "" {
			return "", "", fmt.Errorf("%s restricted: %s", resetPeriod, item.RestrictionReason)
		}
		if !resetID.MatchString(item.ID) {
			return "", "", fmt.Errorf("invalid %s object ID", resetPeriod)
		}
		uri = item.URI
		if uri == "" {
			uri = path + item.ID
		}
		if !resetPath.MatchString(uri) || !strings.HasSuffix(strings.ToLower(strings.TrimSuffix(uri, "/")), "/"+strings.ToLower(item.ID)) {
			return "", "", fmt.Errorf("%s URI does not match its object ID", resetPeriod)
		}
		return root, uri, nil
	}
	return "", "", fmt.Errorf("%s target unavailable: %w", resetPeriod, err)
}

func tripDistance(request rsiRequest, root, statPeriod string) (float64, error) {
	item, err := findPeriod(request, root+"/statistics/?$expand=1&period="+statPeriod, statPeriod)
	if err != nil {
		return 0, err
	}
	var distance struct {
		CurrentValue      *float64
		RestrictionReason string
	}
	if json.Unmarshal(item.Distance, &distance) != nil || distance.CurrentValue == nil ||
		distance.RestrictionReason != "" || *distance.CurrentValue < 0 {
		return 0, fmt.Errorf("%s distance unavailable", statPeriod)
	}
	return *distance.CurrentValue, nil
}

func requireStandstill(request rsiRequest) error {
	data, err := request("get", "/drivingstate/vehicleDynamics/")
	if err != nil {
		return err
	}
	var dynamics []struct {
		VehicleIsStandingStill *bool
	}
	if err := json.Unmarshal(data, &dynamics); err != nil {
		return err
	}
	if len(dynamics) != 1 || dynamics[0].VehicleIsStandingStill == nil ||
		!*dynamics[0].VehicleIsStandingStill {
		return errors.New("vehicle standstill not confirmed")
	}
	return nil
}

func run(request rsiRequest, readOnly, requireStationary bool, pause func(), expected *iidSelection, readIID func() (iidSelection, error)) int {
	resetPeriod, statPeriod := "resetShort", "statShort"
	if expected != nil {
		var eligible bool
		resetPeriod, statPeriod, eligible = expected.resetPeriods()
		if !eligible {
			fmt.Println("Reset skipped: IID selection is not an eligible trip card (period/content/view:", expected.String()+")")
			return 0
		}
		if err := confirmIID(*expected, readIID); err != nil {
			fmt.Fprintln(os.Stderr, "Reset skipped:", err)
			return 1
		}
		requireStationary = true
	}
	root, uri, err := findReset(request, resetPeriod)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	fmt.Printf("Selected %s: %s\n", resetPeriod, uri)
	if before, err := tripDistance(request, root, statPeriod); err == nil {
		fmt.Printf("%s distance before reset (raw): %v\n", statPeriod, before)
	} else {
		fmt.Fprintln(os.Stderr, "Before-reset readback:", err)
	}
	if readOnly {
		return 0
	}
	if requireStationary {
		if err := requireStandstill(request); err != nil {
			fmt.Fprintln(os.Stderr, "Reset skipped:", err)
			return 1
		}
	}
	if expected != nil {
		if err := confirmIID(*expected, readIID); err != nil {
			fmt.Fprintln(os.Stderr, "Reset skipped:", err)
			return 1
		}
	}
	if _, err := request("post", uri, `{"state":"origin"}`); err != nil {
		fmt.Fprintln(os.Stderr, "Reset was not acknowledged:", err)
		return 1
	}
	fmt.Printf("Reset acknowledged. Checking %s distance.\n", statPeriod)
	for attempt := 0; attempt < 3; attempt++ {
		if attempt > 0 {
			pause()
		}
		if after, err := tripDistance(request, root, statPeriod); err == nil {
			fmt.Printf("%s distance after reset (raw): %v\n", statPeriod, after)
			if after == 0 {
				return 0
			}
		} else {
			fmt.Fprintln(os.Stderr, "After-reset readback:", err)
		}
	}
	fmt.Fprintln(os.Stderr, "Reset acknowledged, but zero distance was not observed.")
	return 2
}

func main() {
	port := flag.Int("port", 0, "confirmed local RSI port (default: service registry)")
	readOnly := flag.Bool("read-only", false, "inspect without resetting")
	requireStationary := flag.Bool("require-stationary", false, "verify standstill immediately before resetting")
	readSelection := flag.Bool("read-iid-selection", false, "print the QNX period, right content and view indices")
	matchSelection := flag.String("match-iid-selection", "", "reset only the matching IID selection (period content view)")
	flag.Parse()
	if *port < 0 || *port > 65535 || flag.NArg() != 0 {
		flag.Usage()
		os.Exit(2)
	}
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	readSelectionWithContext := func() (iidSelection, error) { return readIIDSelection(ctx) }
	if *readSelection {
		selection, err := readSelectionWithContext()
		cancel()
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		fmt.Println(selection)
		return
	}
	var expected *iidSelection
	if *matchSelection != "" {
		fields := strings.Fields(*matchSelection)
		if len(fields) != 3 {
			flag.Usage()
			os.Exit(2)
		}
		expected = &iidSelection{period: fields[0], content: fields[1], view: fields[2]}
	}
	pause := func() {
		timer := time.NewTimer(time.Second)
		defer timer.Stop()
		select {
		case <-ctx.Done():
		case <-timer.C:
		}
	}
	status := run(rsiClient(ctx, *port), *readOnly, *requireStationary, pause, expected, readSelectionWithContext)
	cancel()
	os.Exit(status)
}
