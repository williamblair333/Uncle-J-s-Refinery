## 2026-12-25

- **Fixed:** the test that starts the approver service failed now and then on a busy machine with "Connection refused". It connected as soon as the socket file appeared, which is a moment before the service listens. It now retries until its 10-second deadline.
