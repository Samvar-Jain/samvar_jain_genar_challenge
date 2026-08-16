# Data

Place the input dataset here. The shipped sample is
`Bisoprolol_icsr_sample_1068rows.xlsx` (1,068 rows / 1,024 unique cases);
the loader accepts both **.csv** and **.xlsx** and normalizes them to the
same canonical schema. The pipeline's default input path is
`data/Bisoprolol_icsr_sample_1068rows.xlsx`:

```bash
python -m pader.cli run --input data/Bisoprolol_icsr_sample_1068rows.xlsx --auto-approve
```

If your file has a different name, pass `--input path/to/your-file.csv` (or `.xlsx`).

The data is synthetic/derived-public, exercise-only, and must not be
redistributed. It is not committed to this repo.
