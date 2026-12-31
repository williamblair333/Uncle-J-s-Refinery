## 2026-12-31

### Fixed
- Handing a file to agy: the check of the brief now goes by what agy's sandbox really shows. A file under `/tmp` is
  refused at once, because the sandbox has its own empty `/tmp`. Before, agy started and found nothing. A file in the job's scratch folder is
  accepted, and the refusal names that folder.
