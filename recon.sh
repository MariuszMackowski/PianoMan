#!/usr/bin/env bash
# Read-only reconnaissance of a Raspberry Pi used as a MIDI piano host.
# Changes nothing on the system; writes the report to stdout and ./recon-<host>.txt.
# Usage: bash recon.sh   (run with sudo for full process/port info: sudo bash recon.sh)

OUT="recon-$(hostname).txt"

section() { printf '\n===== %s =====\n' "$1"; }
run() {
    printf '\n$ %s\n' "$*"
    if command -v "$1" >/dev/null 2>&1; then
        timeout 10 "$@" 2>&1 | head -n 80
    else
        echo "(command not found: $1)"
    fi
}

{
section "SYSTEM"
run uname -a
run cat /etc/os-release
printf '\n$ model\n'; tr -d '\0' < /proc/device-tree/model 2>/dev/null; echo
run uptime
run free -h
run df -h /
run vcgencmd measure_temp
run nproc

section "USB DEVICES (MIDI controller should be here)"
run lsusb

section "MIDI - ALSA"
run aconnect -l
run aconnect -i
run aconnect -o
run amidi -l
printf '\n$ cat /proc/asound/seq/clients\n'; cat /proc/asound/seq/clients 2>/dev/null | head -n 80

section "AUDIO OUTPUTS"
run aplay -l
printf '\n$ cat /proc/asound/cards\n'; cat /proc/asound/cards 2>/dev/null

section "AUDIO SERVERS / SYNTHS RUNNING"
ps -eo pid,user,etime,args 2>/dev/null \
  | grep -Ei 'fluidsynth|qsynth|pianoteq|timidity|zynaddsubfx|sfizz|linuxsampler|setbfree|yoshimi|jackd|jack|pipewire|wireplumber|pulseaudio|a2jmidi|rtpmidi|raveloxmidi|mod-host|mididings|python|node' \
  | grep -v grep

section "SYSTEMD SERVICES (audio/midi related)"
systemctl list-units --type=service --all --no-pager 2>/dev/null \
  | grep -Ei 'fluid|synth|pianoteq|timidity|jack|pipewire|pulse|midi|audio|piano|sound'
systemctl --user list-units --type=service --all --no-pager 2>/dev/null \
  | grep -Ei 'fluid|synth|pianoteq|timidity|jack|pipewire|pulse|midi|audio|piano|sound'

section "AUTOSTART LOCATIONS"
printf '\n$ crontab -l\n'; crontab -l 2>&1 | grep -v '^#'
printf '\n$ /etc/rc.local\n'; grep -v '^#' /etc/rc.local 2>/dev/null
printf '\n$ ~/.config/autostart\n'; ls -la ~/.config/autostart 2>/dev/null
for f in /etc/systemd/system/*.service ~/.config/systemd/user/*.service; do
    [ -f "$f" ] || continue
    if grep -qiE 'fluid|synth|piano|midi|timidity|jack|sound' "$f"; then
        printf '\n--- %s ---\n' "$f"; cat "$f"
    fi
done

section "INSTALLED PACKAGES (audio/midi/runtime)"
dpkg -l 2>/dev/null | awk '/^ii/{print $2, $3}' \
  | grep -Ei 'fluid|soundfont|synth|timidity|jack|pipewire|pulse|alsa|midi|rtmidi|python3$|python3-pip|nodejs|docker'

section "SOUNDFONTS"
find /usr/share/sounds /usr/share/soundfonts /home -maxdepth 4 \( -iname '*.sf2' -o -iname '*.sf3' -o -iname '*.sfz' \) 2>/dev/null | head -n 30

section "RUNTIMES"
run python3 --version
run pip3 --version
run node --version
run docker --version
run docker ps

section "NETWORK"
run tailscale ip
run tailscale status
run hostname -I
printf '\n$ listening ports\n'; ss -tulpn 2>/dev/null | head -n 50

section "AUDIO GROUP / USER"
run id
} | tee "$OUT"

echo
echo "Report saved to: $(pwd)/$OUT"
