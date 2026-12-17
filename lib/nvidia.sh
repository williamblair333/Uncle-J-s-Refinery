# shellcheck shell=bash
# Shared by install.sh and healthcheck.sh.
has_nvidia_display() {
    [[ -d /proc/driver/nvidia || -e /dev/nvidia0 ]] && return 0
    local device
    for device in "${SYSFS_ROOT:-/sys}"/bus/pci/devices/*; do
        [[ -r $device/vendor && -r $device/class ]] || continue
        [[ $(<"$device/vendor") == 0x10de && $(<"$device/class") == 0x03* ]] && return 0
    done
    return 1
}
