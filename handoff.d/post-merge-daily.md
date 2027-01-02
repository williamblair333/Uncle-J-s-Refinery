## 2027-01-02: the health check is daily

- `healthcheck-notify.sh` runs at 07:00 (`install.sh`), so what a pull leaves unwired can wait a day before it's reported. The hourly check is gitea-infra's own.
