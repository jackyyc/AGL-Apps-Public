package main

import (
	"encoding/json"
	"errors"
	"testing"
)

func TestResetRequiresStandstillBeforePost(t *testing.T) {
	for _, tc := range []struct {
		name, dynamics string
		wantPosts      int
	}{
		{"moving", `[{"vehicleIsStandingStill":false}]`, 0},
		{"unknown", `[{}]`, 0},
		{"stationary", `[{"vehicleIsStandingStill":true}]`, 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			const uri = "/TripComputer/resets/897820ac-a6f7-5ea4-8b78-febadb82cb4d"
			checked, posts := false, 0
			request := func(method, path string, payload ...string) (json.RawMessage, error) {
				switch {
				case method == "post":
					if !checked || path != uri || len(payload) != 1 || payload[0] != `{"state":"origin"}` {
						t.Fatalf("unexpected POST: checked=%t path=%q payload=%q", checked, path, payload)
					}
					posts++
					return nil, nil
				case path == "/TripComputer/resets/":
					return json.RawMessage(`[{"period":"resetShort","id":"897820ac-a6f7-5ea4-8b78-febadb82cb4d","uri":"` + uri + `"}]`), nil
				case path == "/drivingstate/vehicleDynamics/":
					checked = true
					return json.RawMessage(tc.dynamics), nil
				case path == "/TripComputer/statistics/?$expand=1&period=statShort":
					return json.RawMessage(`[{"period":"statShort","distance":{"currentValue":0}}]`), nil
				default:
					t.Fatalf("unexpected request %s %s", method, path)
					return nil, nil
				}
			}
			got := run(request, false, true, func() {}, nil, nil)
			if !checked || posts != tc.wantPosts || (got == 0) != (tc.wantPosts == 1) {
				t.Fatalf("standstill checked=%t POSTs=%d exit=%d", checked, posts, got)
			}
		})
	}
}

func TestCurrentSelectionReset(t *testing.T) {
	for _, tc := range []struct {
		name       string
		start, end iidSelection
		failEnd    bool
		wantPeriod string
	}{
		{"since start", iidSelection{"0", "1", "1"}, iidSelection{"0", "1", "1"}, false, "resetShort"},
		{"long-term", iidSelection{"1", "1", "1"}, iidSelection{"1", "1", "1"}, false, "resetLong"},
		{"since charge", iidSelection{"2", "1", "1"}, iidSelection{}, false, ""},
		{"navigation", iidSelection{"0", "0", "1"}, iidSelection{}, false, ""},
		{"view disallowed", iidSelection{"0", "1", "2"}, iidSelection{}, false, ""},
		{"changed period", iidSelection{"0", "1", "1"}, iidSelection{"1", "1", "1"}, false, ""},
		{"changed to navigation", iidSelection{"1", "1", "1"}, iidSelection{"1", "0", "1"}, false, ""},
		{"read failed", iidSelection{"0", "1", "1"}, iidSelection{}, true, ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			const short = "/TripComputer/resets/897820ac-a6f7-5ea4-8b78-febadb82cb4d"
			const long = "/TripComputer/resets/57972165-2138-54cb-a17d-e73279941b27"
			reads, posts := 0, 0
			read := func() (iidSelection, error) {
				reads++
				if reads == 1 {
					return tc.start, nil
				}
				if tc.failEnd {
					return iidSelection{}, errors.New("unavailable")
				}
				return tc.end, nil
			}
			request := func(method, path string, payload ...string) (json.RawMessage, error) {
				switch {
				case method == "post":
					posts++
					wantURI := short
					if tc.wantPeriod == "resetLong" {
						wantURI = long
					}
					if tc.wantPeriod == "" || reads != 2 || path != wantURI || len(payload) != 1 || payload[0] != `{"state":"origin"}` {
						t.Fatalf("unexpected POST %s after %d reads with %q", path, reads, payload)
					}
					return nil, nil
				case path == "/TripComputer/resets/":
					return json.RawMessage(`[{"period":"resetShort","id":"897820ac-a6f7-5ea4-8b78-febadb82cb4d","uri":"` + short + `"},{"period":"resetLong","id":"57972165-2138-54cb-a17d-e73279941b27","uri":"` + long + `"}]`), nil
				case path == "/drivingstate/vehicleDynamics/":
					return json.RawMessage(`[{"vehicleIsStandingStill":true}]`), nil
				case path == "/TripComputer/statistics/?$expand=1&period=statShort":
					return json.RawMessage(`[{"period":"statShort","distance":{"currentValue":0}}]`), nil
				case path == "/TripComputer/statistics/?$expand=1&period=statLong":
					return json.RawMessage(`[{"period":"statLong","distance":{"currentValue":0}}]`), nil
				default:
					t.Fatalf("unexpected request %s %s", method, path)
					return nil, nil
				}
			}
			run(request, false, true, func() {}, &tc.start, read)
			if (tc.wantPeriod == "" && posts != 0) || (tc.wantPeriod != "" && posts != 1) {
				t.Fatalf("unexpected POST count %d", posts)
			}
		})
	}
}

func TestParseIIDSelection(t *testing.T) {
	const period = `{"name":"PERSISTENCE_CLUSTER_FAHRDATEN_PERIOD_INDEX","persistenceValue":"1"}`
	const content = `{"name":"PERSISTENCE_CLUSTER_RIGHT_TEIL_CONTENT_INDEX","persistenceValue":"1"}`
	const view = `{"name":"PERSISTENCE_CLUSTER_ANZEIGE_INDEX","persistenceValue":"1"}`
	for _, tc := range []struct {
		rows  string
		valid bool
	}{
		{period + "," + content + "," + view, true},
		{period + "," + content, false},
		{period + "," + period + "," + content + "," + view, false},
	} {
		got, err := parseIIDSelection([]byte(`{"status":"ok","data":[` + tc.rows + `]}`))
		if (err == nil) != tc.valid || (tc.valid && got != (iidSelection{"1", "1", "1"})) {
			t.Fatalf("rows %s: got %v, err %v", tc.rows, got, err)
		}
	}
}
