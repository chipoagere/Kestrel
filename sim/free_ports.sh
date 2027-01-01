#!/usr/bin/env bash
# Close simulator programs left over from an earlier run that still hold the
# ports given, e.g.  sim/free_ports.sh 5760 5762 5763 5770
# MAVProxy can outlive its tmux tab. While it holds 5770 the next one can't
# start, and ArduPilot goes down with it.
# Only ever closes MAVProxy and ArduPilot. Anything else is named, not touched.
holders() { ss -ltnpH "sport = :$1" 2>/dev/null | grep -oP 'pid=\K\d+' | sort -u; }
family() { echo "$1"; for C in $(pgrep -P "$1"); do family "$C"; done; }    # a program and its windows
taken() { [ -n "$(ss -ltnH "sport = :$1")" ]; }

PIDS=
for PORT in "$@"; do
  for PID in $(holders "$PORT"); do
    WHAT=$(tr '\0' ' ' 2>/dev/null < "/proc/$PID/cmdline")
    case $WHAT in
      *mavproxy.py*|*/arducopter\ *)
        echo "Closing a leftover from an earlier run on port $PORT (process $PID)."
        PIDS="$PIDS $(family "$PID")" ;;
      *) echo "Port $PORT is in use by another program: ${WHAT:0:300}(process $PID). Close it, then try again."
         exit 1 ;;
    esac
  done
done
if [ -n "$PIDS" ]; then
  kill $PIDS 2>/dev/null
  for _ in $(seq 20); do kill -0 $PIDS 2>/dev/null || break; sleep 0.25; done    # 5 s to close tidily
  kill -9 $PIDS 2>/dev/null
  sleep 0.5
fi
for PORT in "$@"; do
  if taken "$PORT"; then echo "Port $PORT is still in use. Run 'wsl --shutdown' in PowerShell, then try again."; exit 1; fi
done
exit 0
