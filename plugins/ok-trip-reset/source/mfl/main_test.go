package main

import (
	"context"
	"io"
	"net/http"
	"slices"
	"strings"
	"testing"
	"time"
)

func TestTouchProbe(t *testing.T) {
	for _, tc := range []struct {
		name, rawDuring, iidDuring, want string
		ticks                            int
		gap                              time.Duration
		idle                             bool
	}{
		{"pure touch", "touched", "touched", "TOUCH ONLY", 25, 0, true},
		{"too brief", "touched", "touched", "TOUCH OUTSIDE TEST WINDOW", 5, 0, true},
		{"stuck touch", "touched", "touched", "TOUCH OUTSIDE TEST WINDOW", 100, 0, true},
		{"physical press", "pressedNormal", "touched", "TOUCH REJECTED", 25, 0, true},
		{"instrument press", "touched", "pressedNormal", "TOUCH REJECTED", 25, 0, true},
		{"missed samples", "touched", "touched", "TOUCH REJECTED", 25, 240 * time.Millisecond, true},
		{"launch during contact", "touched", "touched", "", 25, 0, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			p := touchProbe{}
			now := time.Unix(1, 0)
			var results []string
			step := func(raw, iid string) {
				now = now.Add(pollInterval)
				if result := p.read(now, map[string]keyState{
					okName: {AdvancedState: raw}, iidCommonOK: {AdvancedState: iid},
				}); result != "" {
					results = append(results, result)
				}
			}
			if tc.idle {
				step("noState", "noState")
			}
			step("touched", "touched")
			for i := 0; i < tc.ticks; i++ {
				step("touched", "touched")
			}
			now = now.Add(tc.gap)
			step(tc.rawDuring, tc.iidDuring)
			step("touched", "touched")
			step("noState", "noState")
			if p.confirmed != (tc.want == "TOUCH ONLY") {
				t.Fatalf("one-shot confirmed=%t with results %q", p.confirmed, results)
			}
			if tc.want == "" && len(results) == 0 {
				return
			}
			if len(results) != 1 || !strings.HasPrefix(results[0], tc.want) {
				t.Fatalf("got %q, want a single result starting with %q", results, tc.want)
			}
		})
	}
}

type responseTransport func(*http.Request) (*http.Response, error)

func (r responseTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	return r(req)
}

func TestReadKeysWithIIDTargets(t *testing.T) {
	client := &http.Client{Transport: responseTransport(func(req *http.Request) (*http.Response, error) {
		if req.Method != http.MethodGet || req.URL.String() != endpoint {
			t.Fatalf("unexpected request: %s %s", req.Method, req.URL)
		}
		return &http.Response{StatusCode: http.StatusOK, Body: io.NopCloser(strings.NewReader(
			`{"status":"ok","data":[{"name":"mflOkKeyState"},{"name":"iid_common_confirmation_target_virtual_state"},{"name":"iid_fas_confirmation_target_virtual_state"},{"name":"touch"}]}`))}, nil
	})}
	for _, want := range []struct {
		iid   bool
		count int
	}{{false, 1}, {true, 3}} {
		got, err := readKeys(context.Background(), client, want.iid)
		if err != nil || len(got) != want.count {
			t.Fatalf("iid=%t: keys=%v, error=%v", want.iid, got, err)
		}
		if _, ok := got[okName]; !ok {
			t.Fatal("physical OK key is missing")
		}
		if _, ok := got[iidCommonOK]; ok != want.iid {
			t.Fatal("unexpected IID common target inclusion")
		}
		if _, ok := got[iidFasOK]; ok != want.iid {
			t.Fatal("unexpected IID FAS target inclusion")
		}
	}
}

func TestTripPreview(t *testing.T) {
	cases := []struct {
		name   string
		start  int
		states []string
		want   []string
		end    int
	}{
		{"short switches only on release", 0,
			[]string{"touched", "pressedNormal", "touched", "noState"},
			[]string{"", "", "", "would switch to long-term"}, 1},
		{"long since start", 0,
			[]string{"pressedNormal", "longPressNormal1", "longPressNormal2", "noState"},
			[]string{"", "would reset since start (resetShort)", "", ""}, 0},
		{"long cumulative", 1,
			[]string{"pressedNormal", "longPressNormal1", "longPressNormal1", "touched", "noState"},
			[]string{"", "would reset long-term (resetLong)", "", "", ""}, 1},
		{"long since charge", 2,
			[]string{"pressedNormal", "longPressNormal1", "noState"},
			[]string{"", "since charge: long press ignored", ""}, 2},
		{"short since charge", 2, []string{"pressedNormal", "noState"},
			[]string{"", "would switch to since start"}, 0},
		{"touch only", 0, []string{"touched", "noState"}, []string{"", ""}, 0},
		{"no press observed", 1, []string{"longPressNormal1", "noState"}, []string{"", ""}, 1},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			preview := tripPreview{period: tc.start}
			var actions []string
			for _, state := range tc.states {
				actions = append(actions, preview.onOK(state))
			}
			if !slices.Equal(actions, tc.want) || preview.period != tc.end {
				t.Fatalf("actions %q, period %d; want %q, period %d",
					actions, preview.period, tc.want, tc.end)
			}
		})
	}
}

func TestTripPreviewCancelsOnLostInput(t *testing.T) {
	preview := tripPreview{period: 1}
	preview.onOK("pressedNormal")
	preview.cancel()
	for _, state := range []string{"longPressNormal1", "noState"} {
		if action := preview.onOK(state); action != "" {
			t.Fatalf("unexpected action after lost input: %q", action)
		}
	}
}
