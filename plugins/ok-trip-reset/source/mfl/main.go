package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/exec"
	"os/signal"
	"sort"
	"strings"
	"syscall"
	"time"
)

const endpoint = "http://[::1]:49611/input/keyStates/"
const pollInterval = 60 * time.Millisecond
const okName = "mflOkKeyState"
const iidCommonOK = "iid_common_confirmation_target_virtual_state"
const iidFasOK = "iid_fas_confirmation_target_virtual_state"
const minTouch = 1200 * time.Millisecond
const maxTouch = 4 * time.Second
const maxTouchSampleGap = 3 * pollInterval

// touchProbe accepts a continuous capacitive contact only after release.
type touchProbe struct {
	ready       bool
	start, last time.Time
	confirmed   bool
}

type iidTouchSnapshot struct {
	selection string
	readAt    time.Time
	err       error
}

type iidTouchReset struct {
	start     <-chan iidTouchSnapshot
	selection string
}

func (r *iidTouchReset) capture(ctx context.Context) {
	result := make(chan iidTouchSnapshot, 1)
	r.start = result
	go func() {
		result <- readTouchSnapshot(ctx, "./reset-since-start-agl")
	}()
}

func readTouchSnapshot(ctx context.Context, worker string) iidTouchSnapshot {
	ctx, cancel := context.WithTimeout(ctx, 3500*time.Millisecond)
	defer cancel()
	cmd := touchCommand(ctx, worker, "--read-iid-selection")
	output, err := cmd.Output()
	return iidTouchSnapshot{strings.TrimSpace(string(output)), time.Now(), err}
}

var touchCommand = func(ctx context.Context, worker string, args ...string) *exec.Cmd {
	cmd := exec.CommandContext(ctx, worker, args...)
	cmd.WaitDelay = time.Second
	return cmd
}

func (r *iidTouchReset) onRelease(now time.Time) {
	select {
	case snapshot := <-r.start:
		if snapshot.err == nil && snapshot.readAt.Before(now) && snapshot.selection != "" {
			r.selection = snapshot.selection
			fmt.Println("IID at touch start (period/content/view):", r.selection)
		}
	default:
	}
}

func touchState(key keyState) bool {
	return (key.SimpleState == "" || key.SimpleState == "released") &&
		(key.AdvancedState == "" || key.AdvancedState == "noState" || key.AdvancedState == "touched")
}

func (p *touchProbe) read(now time.Time, keys map[string]keyState) string {
	raw, rawOK := keys[okName]
	target, targetOK := keys[iidCommonOK]
	if !rawOK || !targetOK || raw.AdvancedState == "" || !touchState(raw) || !touchState(target) ||
		(!p.last.IsZero() && now.Sub(p.last) > maxTouchSampleGap) {
		sawTouch := !p.start.IsZero()
		*p = touchProbe{}
		if sawTouch {
			return fmt.Sprintf("TOUCH REJECTED: physical=%q/%q cluster=%q/%q or sampling interrupted",
				raw.AdvancedState, raw.SimpleState, target.AdvancedState, target.SimpleState)
		}
		return ""
	}
	p.last = now
	if raw.AdvancedState == "touched" && p.ready && p.start.IsZero() {
		p.start = now
		return ""
	}
	if raw.AdvancedState != "noState" || target.AdvancedState == "touched" {
		return ""
	}
	if !p.start.IsZero() {
		held := now.Sub(p.start)
		p.start = time.Time{}
		if held >= minTouch && held <= maxTouch {
			p.confirmed = true
			return fmt.Sprintf("TOUCH ONLY: %s, no press observed", held.Round(time.Millisecond))
		}
		return fmt.Sprintf("TOUCH OUTSIDE TEST WINDOW: %s", held.Round(time.Millisecond))
	}
	p.ready = true
	return ""
}

var tripPeriods = [...]string{"since start", "long-term", "since charge"}

// tripPreview models the actions a focused trip card would take.
// Its period is simulated and it issues no vehicle commands.
type tripPreview struct {
	period, pressedPeriod int
	pressed, held         bool
}

func (p *tripPreview) cancel() {
	p.pressed, p.held = false, false
}

func (p *tripPreview) onOK(state string) string {
	switch {
	case state == "pressedNormal":
		if !p.pressed {
			p.pressedPeriod, p.pressed = p.period, true
		}
	case nativeLong(state):
		if !p.pressed || p.held {
			return ""
		}
		p.held = true
		switch p.pressedPeriod {
		case 0:
			return "would reset since start (resetShort)"
		case 1:
			return "would reset long-term (resetLong)"
		case 2:
			return "since charge: long press ignored"
		}
	case state == "noState":
		short := p.pressed && !p.held
		p.cancel()
		if short {
			p.period = (p.pressedPeriod + 1) % len(tripPeriods)
			return "would switch to " + tripPeriods[p.period]
		}
	case state != "touched":
		p.cancel()
	}
	return ""
}

type keyState struct {
	Name, SimpleState, AdvancedState string
	DeltaTime                        *int
}

func readKeys(ctx context.Context, client *http.Client, iidTargets bool) (map[string]keyState, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, endpoint, nil)
	if err != nil {
		return nil, err
	}
	resp, err := client.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("HTTP %s", resp.Status)
	}
	var reply struct {
		Status string
		Data   []keyState
	}
	if err := json.NewDecoder(io.LimitReader(resp.Body, 256<<10)).Decode(&reply); err != nil {
		return nil, err
	}
	if reply.Status != "ok" {
		return nil, fmt.Errorf("VIWI status %q", reply.Status)
	}
	keys := make(map[string]keyState)
	for _, state := range reply.Data {
		if strings.HasPrefix(strings.ToLower(state.Name), "mfl") ||
			(iidTargets && (state.Name == iidCommonOK || state.Name == iidFasOK)) {
			keys[state.Name] = state
		}
	}
	if len(keys) == 0 {
		return nil, fmt.Errorf("no MFL keys in response")
	}
	return keys, nil
}

func nativeLong(state string) bool {
	switch strings.ToLower(state) {
	case "longpressnormal1", "longpressnormal2", "longpressnormal3",
		"longpress1strong", "longpress2strong", "longpress3strong":
		return true
	}
	return false
}

func active(k keyState) bool {
	for _, state := range []string{k.SimpleState, k.AdvancedState} {
		state = strings.ToLower(state)
		if strings.HasPrefix(state, "pressed") || strings.HasPrefix(state, "touched") ||
			strings.HasPrefix(state, "down") || state == "virtualpressed" || nativeLong(state) {
			return true
		}
	}
	return false
}

type observation struct {
	changes   int
	native    map[string]bool
	holdStart time.Time
	longest   time.Duration
}

func (o *observation) record(now time.Time, before, after keyState) {
	o.changes++
	if nativeLong(after.AdvancedState) {
		o.native[after.AdvancedState] = true
	}
	if !active(before) && active(after) {
		o.holdStart = now
	}
	if active(before) && !active(after) && !o.holdStart.IsZero() {
		o.longest = max(o.longest, now.Sub(o.holdStart))
		o.holdStart = time.Time{}
	}
}

func sample(ctx context.Context, client *http.Client, label string, duration time.Duration, preview *tripPreview, iidTargets bool, touch *touchProbe, once bool, reset *iidTouchReset) {
	fmt.Printf("\n%s (%s)\n", label, duration)
	ctx, stop := context.WithTimeout(ctx, duration)
	defer stop()
	ticker := time.NewTicker(pollInterval)
	defer ticker.Stop()
	observed := make(map[string]*observation)
	var previous map[string]keyState
	failures, samples := 0, 0
	for ctx.Err() == nil {
		keys, err := readKeys(ctx, client, iidTargets)
		now := time.Now()
		if touch != nil {
			wasTouching := !touch.start.IsZero()
			if result := touch.read(now, keys); result != "" {
				fmt.Println(result)
			}
			if reset != nil && !wasTouching && !touch.start.IsZero() {
				reset.capture(ctx)
			}
			if once && touch.confirmed {
				if reset != nil {
					reset.onRelease(now)
				}
				return
			}
		}
		if err != nil && ctx.Err() == nil {
			if failures == 0 {
				fmt.Fprintln(os.Stderr, "GET:", err)
			}
			failures++
			previous = nil
			if preview != nil {
				preview.cancel()
			}
			for _, o := range observed {
				o.holdStart = time.Time{}
			}
		} else if err == nil {
			samples++
			if preview != nil {
				before, hadOK := previous[okName]
				after, hasOK := keys[okName]
				if !hadOK || !hasOK {
					preview.cancel()
				} else if before.AdvancedState != after.AdvancedState {
					if action := preview.onOK(after.AdvancedState); action != "" {
						fmt.Println("PREVIEW:", action)
					}
				}
			}
			for name, state := range keys {
				before, exists := previous[name]
				if !exists || (before.SimpleState == state.SimpleState && before.AdvancedState == state.AdvancedState) {
					continue
				}
				o := observed[name]
				if o == nil {
					o = &observation{native: make(map[string]bool)}
					observed[name] = o
				}
				o.record(now, before, state)
				delta := ""
				if state.DeltaTime != nil {
					delta = fmt.Sprintf(" deltaTime=%dms", *state.DeltaTime)
				}
				fmt.Printf("%s %s simple=%q -> %q advanced=%q -> %q%s\n",
					now.Format("15:04:05.000"), name, before.SimpleState, state.SimpleState,
					before.AdvancedState, state.AdvancedState, delta)
			}
			previous = keys
		}
		select {
		case <-ctx.Done():
		case <-ticker.C:
		}
	}
	fmt.Printf("Samples: %d, failed reads: %d\n", samples, failures)
	if len(observed) == 0 {
		fmt.Println("No monitored key state transitions observed in this phase.")
		return
	}
	names := make([]string, 0, len(observed))
	for name := range observed {
		names = append(names, name)
	}
	sort.Strings(names)
	for _, name := range names {
		o := observed[name]
		var states []string
		for state := range o.native {
			states = append(states, state)
		}
		sort.Strings(states)
		hold := "not measured"
		if o.longest > 0 {
			hold = o.longest.Round(time.Millisecond).String()
		}
		native := "not observed"
		if len(states) > 0 {
			native = strings.Join(states, ", ")
		}
		fmt.Printf("%s: changes=%d, sampled active duration=%s, native long-press=%s\n",
			name, o.changes, hold, native)
	}
}

var pluginAction func(context.Context, *http.Client) error

func main() {
	phase := flag.String("phase", "both", "sample both, short, long, or touch only")
	period := flag.Int("preview-period", -1, "simulate a focused trip card starting at 0=since start, 1=long-term, or 2=since charge")
	iidTargets := flag.Bool("iid-targets", false, "also sample the QNX instrument cluster's common and FAS confirmation targets")
	touchOnce := flag.Bool("touch-once", false, "exit successfully after one verified pure touch, or fail if none is seen")
	touchReset := flag.Bool("touch-reset-current", false, "reset the eligible IID trip period after one verified pure touch")
	flag.Parse()
	if (*phase != "both" && *phase != "short" && *phase != "long" && *phase != "touch") ||
		*period < -1 || *period >= len(tripPeriods) || (*phase == "touch" && *period != -1) ||
		((*touchOnce || *touchReset) && *phase != "touch") {
		flag.Usage()
		os.Exit(2)
	}
	if *phase == "touch" {
		*iidTargets = true
	}

	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	client := &http.Client{
		Timeout:       250 * time.Millisecond,
		Transport:     &http.Transport{},
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	if pluginAction != nil {
		if err := pluginAction(ctx, client); err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		return
	}
	keys, err := readKeys(ctx, client, *iidTargets)
	if err != nil {
		fmt.Fprintln(os.Stderr, "Cannot read AGL input service:", err)
		os.Exit(1)
	}
	_, present := keys[okName]
	fmt.Printf("Keys monitored: %d, %s present: %t\n", len(keys), okName, present)
	if *iidTargets {
		_, common := keys[iidCommonOK]
		_, fas := keys[iidFasOK]
		fmt.Printf("IID confirmation targets present: common=%t FAS=%t\n", common, fas)
	}
	fmt.Println("Keep the car parked. Use only the steering wheel OK key.")
	if *phase == "touch" {
		probe := &touchProbe{}
		var reset *iidTouchReset
		if *touchReset {
			reset = &iidTouchReset{}
		}
		once := *touchOnce || *touchReset
		sample(ctx, client, "TOUCH: rest a finger lightly on OK for 2 seconds without clicking, then lift",
			60*time.Second, nil, true, probe, once, reset)
		if once && (!probe.confirmed || ctx.Err() != nil) {
			fmt.Fprintln(os.Stderr, "No verified pure touch. Reset skipped.")
			os.Exit(3)
		}
		if reset != nil {
			if reset.selection == "" {
				fmt.Fprintln(os.Stderr, "Reset skipped: IID selection was not confirmed during touch.")
				os.Exit(4)
			}
			actionCtx, stop := context.WithTimeout(ctx, 30*time.Second)
			cmd := exec.CommandContext(actionCtx, "./reset-since-start-agl", "--match-iid-selection", reset.selection)
			cmd.Stdout, cmd.Stderr = os.Stdout, os.Stderr
			err := cmd.Run()
			stop()
			if err != nil {
				fmt.Fprintln(os.Stderr, "Trip reset test ended:", err)
				os.Exit(1)
			}
		}
		return
	}
	var preview *tripPreview
	if *period >= 0 {
		preview = &tripPreview{period: *period}
		fmt.Println("Preview starting period:", tripPeriods[*period])
	}
	if *phase == "short" {
		sample(ctx, client, "SHORT: tap OK, release and repeat", 25*time.Second, preview, *iidTargets, nil, false, nil)
		return
	}
	if *phase == "long" {
		sample(ctx, client, "LONG: hold OK for 3 seconds, release and repeat", 25*time.Second, preview, *iidTargets, nil, false, nil)
		return
	}
	sample(ctx, client, "SHORT: wait one second, tap OK, release and repeat", 10*time.Second, preview, *iidTargets, nil, false, nil)
	if ctx.Err() == nil {
		sample(ctx, client, "LONG: wait one second, hold OK for 2-3 seconds, release and repeat", 15*time.Second, preview, *iidTargets, nil, false, nil)
	}
}
