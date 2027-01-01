## 2027-01-01

### Fixed
- The host collector no longer forgets that a host's SSH name leads to another machine when that machine is off for a
  night. The health check's warning about it had disappeared, and the host looked like one that was only switched off.
