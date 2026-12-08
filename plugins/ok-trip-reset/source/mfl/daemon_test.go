package main

import (
	"context"
	"errors"
	"slices"
	"testing"
	"time"
)

func TestContinuousTouchUsesOnlyCurrentContact(t *testing.T) {
	ctx := context.Background()
	now := time.Unix(1, 0)
	var touch continuousTouch
	var results []string
	var query chan iidTouchSnapshot
	var contact context.Context
	capture := func(ctx context.Context) <-chan iidTouchSnapshot {
		contact = ctx
		query = make(chan iidTouchSnapshot, 1)
		return query
	}
	step := func(raw, iid string) {
		now = now.Add(pollInterval)
		var keys map[string]keyState
		if raw != "" {
			keys = map[string]keyState{okName: {AdvancedState: raw}, iidCommonOK: {AdvancedState: iid}}
		}
		if released, selection := touch.step(ctx, now, keys, capture); released {
			results = append(results, selection)
		}
	}
	hold := func() {
		for range 23 {
			step("touched", "touched")
		}
	}
	idle := func() { step("noState", "noState") }
	complete := func(selection string) { query <- iidTouchSnapshot{selection: selection, readAt: now} }

	for _, selection := range []string{"0 1 1", "1 1 1"} {
		idle()
		hold()
		complete(selection)
		idle()
		if contact.Err() != context.Canceled {
			t.Fatal("finished contact is still active")
		}
		// Holding the button during reset must not rearm on the first sample.
		hold()
		idle()
	}

	idle()
	hold()
	complete("0 1 1")
	step("touched", "pressedNormal")
	idle()
	if contact.Err() != context.Canceled {
		t.Fatal("press did not cancel snapshot")
	}

	hold()
	stale := query
	step("", "")
	if contact.Err() != context.Canceled {
		t.Fatal("input loss did not cancel snapshot")
	}
	hold()
	idle()
	hold()
	stale <- iidTouchSnapshot{selection: "0 1 1", readAt: now}
	idle()

	idle()
	hold()
	query <- iidTouchSnapshot{selection: "0 1 1", readAt: now.Add(pollInterval)}
	idle()

	idle()
	hold()
	query <- iidTouchSnapshot{selection: "0 1 1", readAt: now, err: errors.New("unavailable")}
	idle()

	if want := []string{"0 1 1", "1 1 1", "", "", ""}; !slices.Equal(results, want) {
		t.Fatalf("release results %q, want %q", results, want)
	}
}
