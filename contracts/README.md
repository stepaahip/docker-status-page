# Contracts between the collector and the dashboard

The two services share no code: they meet in the SQLite file and in the request files of the
trigger directory. These files say what both sides rely on, and the tests of **both** services
check themselves against them, so a change on one side only fails in CI.

| File | Content | Collector test | Frontend test |
| --- | --- | --- | --- |
| `schema.sql` | Database schema (generated) | `init_schema()` creates exactly this | Test databases are created from it |
| `sample_rows.json` | Rows the collector writes for a sample host, with the JSON inside the columns (generated) | A pass over the sample host writes exactly these rows | The pages show them |
| `file_protocol.json` | Request and result files: refresh, logs, inspect, settings (edited by hand) | Accepts the requests, writes such results | Writes such requests, reads the results |
| `settings.json` | Keys of the Settings page, valid and invalid values of the `DASHBOARD_*` settings, which both services check (edited by hand) | Same keys, same verdicts | Same keys, same verdicts |

After an intended change of the schema or of the stored data, regenerate the generated files,
look at the diff and update the dashboard:

```bash
cd collector && UPDATE_CONTRACTS=1 python3 -m pytest tests/test_contracts.py
```

Only the tests use this directory; it is not part of the Docker images.
