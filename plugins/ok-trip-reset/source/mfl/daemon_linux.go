package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"log"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
	"time"
)

const pluginID = "ok-trip-reset"

func init() {
	flag.Func("plugin-action", "BetterMEB lifecycle action (serve or cleanup)", func(action string) error {
		switch action {
		case "serve", "cleanup":
			pluginAction = func(ctx context.Context, client *http.Client) error {
				return runPlugin(ctx, client, action)
			}
			return nil
		default:
			return fmt.Errorf("unknown plugin action %q", action)
		}
	})
}

func runPlugin(ctx context.Context, client *http.Client, action string) error {
	pluginDir, dataDir, tmpDir := os.Getenv("PLUGIN_DIR"), os.Getenv("PLUGIN_DATA_DIR"), os.Getenv("PLUGIN_TMP_DIR")
	if os.Getenv("PLUGIN_ID") != pluginID || !filepath.IsAbs(pluginDir) || !filepath.IsAbs(dataDir) || !filepath.IsAbs(tmpDir) {
		return fmt.Errorf("%s requires its BetterMEB plugin paths and identity", pluginID)
	}
	for _, dir := range []string{dataDir, tmpDir} {
		if err := os.MkdirAll(dir, 0700); err != nil {
			return err
		}
	}
	lock, err := os.OpenFile(filepath.Join(dataDir, "instance.lock"), os.O_CREATE|os.O_RDWR, 0600)
	if err != nil {
		return err
	}
	defer lock.Close()
	if err := syscall.Flock(int(lock.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		return fmt.Errorf("cannot acquire plugin instance lock: %w", err)
	}
	readyPath := filepath.Join(tmpDir, "ready")
	statusPath := filepath.Join(tmpDir, "cleanup.status")
	if err := removeReceipt(readyPath); err != nil {
		return err
	}
	if action == "cleanup" {
		return os.WriteFile(statusPath, []byte("CLEAN\n"), 0600)
	}
	if err := removeReceipt(statusPath); err != nil {
		return err
	}
	defer removeReceipt(readyPath)
	worker := filepath.Join(pluginDir, "bin", "reset-since-start-agl")
	if err := syscall.Access(worker, 1); err != nil {
		return fmt.Errorf("reset worker is not executable: %w", err)
	}
	// Keep workers in the supervisor's process group. If the daemon is killed
	// directly, the worker receives TERM and cancels its in-flight command.
	touchCommand = func(ctx context.Context, worker string, args ...string) *exec.Cmd {
		cmd := exec.CommandContext(ctx, worker, args...)
		cmd.SysProcAttr = &syscall.SysProcAttr{Pdeathsig: syscall.SIGTERM}
		cmd.Cancel = func() error { return cmd.Process.Signal(syscall.SIGTERM) }
		cmd.WaitDelay = 2 * time.Second
		return cmd
	}
	return serveTouches(ctx, client, worker, func() error {
		if err := os.WriteFile(readyPath, []byte("READY\n"), 0600); err != nil {
			return err
		}
		log.Print("OK long-touch trip reset ready")
		return nil
	})
}

func removeReceipt(path string) error {
	if err := os.Remove(path); err != nil && !errors.Is(err, os.ErrNotExist) {
		return err
	}
	return nil
}
