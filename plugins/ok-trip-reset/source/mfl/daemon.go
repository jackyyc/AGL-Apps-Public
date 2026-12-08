package main

import (
	"context"
	"fmt"
	"log"
	"net/http"
	"os"
	"sync"
	"time"
)

// Each contact owns its snapshot. Neither an interrupted contact nor a query
// that finishes after release may supply a selection to the reset worker.
type continuousTouch struct {
	probe  touchProbe
	start  <-chan iidTouchSnapshot
	cancel context.CancelFunc
}

func (t *continuousTouch) step(ctx context.Context, now time.Time, keys map[string]keyState,
	capture func(context.Context) <-chan iidTouchSnapshot) (released bool, selection string) {
	wasTouching := !t.probe.start.IsZero()
	t.probe.read(now, keys)
	isTouching := !t.probe.start.IsZero()
	if !wasTouching && isTouching {
		var contact context.Context
		contact, t.cancel = context.WithCancel(ctx)
		t.start = capture(contact)
	}
	if !wasTouching || isTouching {
		return false, ""
	}
	defer t.cancel()
	defer func() { t.start, t.cancel = nil, nil }()
	if !t.probe.confirmed {
		return false, ""
	}
	t.probe = touchProbe{}
	select {
	case snapshot := <-t.start:
		if snapshot.err == nil && snapshot.readAt.Before(now) {
			return true, snapshot.selection
		}
	default:
	}
	return true, ""
}

func pausePolling(ctx context.Context, delay time.Duration) bool {
	timer := time.NewTimer(delay)
	defer timer.Stop()
	select {
	case <-ctx.Done():
		return false
	case <-timer.C:
		return true
	}
}

func serveTouches(ctx context.Context, client *http.Client, worker string, ready func() error) error {
	ctx, cancel := context.WithCancel(ctx)
	var snapshots sync.WaitGroup
	defer func() {
		cancel()
		snapshots.Wait()
	}()
	busy := make(chan struct{}, 1)
	capture := func(contact context.Context) <-chan iidTouchSnapshot {
		select {
		case busy <- struct{}{}:
		default:
			return nil
		}
		result := make(chan iidTouchSnapshot, 1)
		snapshots.Add(1)
		go func() {
			defer snapshots.Done()
			defer func() { <-busy }()
			result <- readTouchSnapshot(contact, worker)
		}()
		return result
	}

	var touch continuousTouch
	var lastInputError time.Time
	started := false
	delay := time.Duration(0)
	for pausePolling(ctx, delay) {
		keys, err := readKeys(ctx, client, true)
		now := time.Now()
		if _, present := keys[iidCommonOK]; err == nil && (!present || keys[okName].AdvancedState == "") {
			err = fmt.Errorf("OK key or IID confirmation target missing")
		}
		if err == nil && !started {
			err = readTouchSnapshot(ctx, worker).err
			if err == nil && ctx.Err() == nil {
				if err := ready(); err != nil {
					return err
				}
				started = true
				// Discard input sampled before the readiness check.
				continue
			}
		}
		if err != nil {
			touch.step(ctx, now, nil, capture)
			if ctx.Err() == nil && now.Sub(lastInputError) >= 30*time.Second {
				log.Printf("waiting for key/IID input: %v", err)
				lastInputError = now
			}
			delay = time.Second
			continue
		}
		delay = pollInterval
		if ctx.Err() != nil {
			break
		}
		released, selection := touch.step(ctx, now, keys, capture)
		if !released {
			continue
		}
		if selection == "" {
			log.Print("reset skipped: IID selection unavailable during contact")
			continue
		}
		resetCurrent(ctx, worker, selection)
	}
	return nil
}

func resetCurrent(ctx context.Context, worker, selection string) {
	ctx, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	cmd := touchCommand(ctx, worker, "--match-iid-selection", selection)
	cmd.Stdout, cmd.Stderr = os.Stdout, os.Stderr
	if err := cmd.Run(); err != nil && ctx.Err() != context.Canceled {
		log.Printf("reset action ended: %v", err)
	}
}
