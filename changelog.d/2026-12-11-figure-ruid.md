- QF 3.3 figure workflow: the builder and checker kill and survivor checks match processes by effective OR real
  uid (`pkill -u` and `-U`, `ps -L -u -U`). A setuid child of builder (euid 0, real uid builder) can no longer
  escape the kill or the check.
