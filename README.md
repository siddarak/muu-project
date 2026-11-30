# NYC Citi Bike · August 2026

Cornell ORIE 5530 · Siddhesh Darak and Nihar Degaonkar

[Read the report](Citi_Bike_report.pdf) · [Open the assignment](context/assignment.pdf) · [Warm-up notebook](Warm_up.ipynb) · [Station models notebook](Station_models.ipynb) · [Editable report](report/Citi_Bike_report.tex)

How often will a busy station run out of bikes, and would moving five bikes help? We use August trips and archived station counts to study three Manhattan stations. A separate citywide model ranks likely return stations when a bike is picked up. The notebooks include saved outputs. The project also contains the six source trip files and the station readings used in the report.

## Follow a number from the report to the code

Cell numbers refer to the numbered **code** cells in the saved notebooks. Each row below names the function that does the calculation and the files containing the result. The Markdown note after station selection has no number.

| Report | Notebook cells | Calculation and evidence |
|---|---|---|
| p. 1 · Cleaning and warm-up Q1–6 | [Warm-up](Warm_up.ipynb) 1–2 load and clean. Cells 3–8 answer Q1–6 in order. | Cell 3 groups rides into two-minute bins. Cell 4 computes the mean, variance and share over 20 minutes. Cells 5–6 change the denominator for the two conditional probabilities. Cells 7–8 compare duration by bike type and bike type among short rides. The batch run saves [file counts](results/file_counts.csv), [duration bins](results/duration_histogram.csv) and [warm-up totals](results/warmup.json). |
| p. 2 · Stations and time blocks | [Station models](Station_models.ipynb) 1–5 | [prepare.py](prepare.py) counts each known pickup and return on its own August weekday. Cell 2 ranks [all stations](results/station_ranking.csv). Cell 3 uses the [top ten](results/top10_station_selection.csv) to compare net returns at ranks 2–4. Cells 4–5 check five-minute readings and short empty spells. |
| p. 3 · Part I Q1, transition estimates | Station 4–8 | In [stations.py](stations.py), `station_panel` pairs successive readings and attaches the trips between them. `fit` estimates the chance of each next count. [Five-minute pairs](results/five_minute_intervals.csv), [quality counts](results/station_quality.json), [example transition rows](results/transition_examples.csv). |
| p. 4 · Part I Q2, matrix comparison | Station 9 | Each of the [six matrices](results/matrices/) has one row per current bike count and one column per next count. Compare the same starting count across stations and blocks. The cell checks its matrices against the saved CSVs. |
| p. 5 · Part I Q3–4, long-run availability | Station 10–11 | `stationary` solves for the [long-run probabilities](results/stationary.csv). Cell 10 checks uniqueness and the solution. Cell 11 compares these estimates with August readings and a second fit for rarely observed counts. [Station summaries](results/station_summary.csv). |
| p. 6 · Part II Q1, empty-station risk | Station 12 | `paths` simulates each shift, starting at the median observed opening. [Sample paths](results/sample_paths.csv) illustrate the runs. [openings.py](openings.py) calculates risk across actual openings and counts observed shifts with an empty reading. [Opening comparison](results/opening_sensitivity.csv). |
| p. 7 · Part II Q2, transfer and forecast accuracy | Station 13–14 | `intervention` compares mornings with and without the same five-bike move and measures minutes with at most two bikes at both stations. `validate` tests five- and thirty-minute forecasts on the final six weekdays against keeping the current count. [Transfer experiment](results/transfer_experiment.csv) · [Forecast errors](results/station_validation.csv). |
| p. 8 · Destination extension | Station 15 | [destinations.py](destinations.py) counts observed pickup–return pairs, tunes the model, and evaluates it on August 24–31. Cell 15 reconstructs the held-out accuracy and one pickup example. [Fit and sample sizes](results/destination_fit.json) · [Accuracy](results/destination_validation.csv) · [Example rankings](results/destination_examples.csv). |

**One calculation to check first.** On page 3, Pier 61 had one rentable bike at the start of 102 weekday evening intervals. It was empty five minutes later in 45. Station cell 7 reproduces the observed fraction, 45/102 or 44.1%. Cell 8 adds the weighted evidence from nearby starting counts and recorded trips. The resulting 38.9% is the fitted transition probability used in the matrix on page 4.

## What each part of the repository contains

| Files | Purpose |
|---|---|
| [input/trips/](input/trips/) | The six original NYC trip partitions, losslessly compressed as CSVs. The [SHA-256 manifest](input/trips/SHA256SUMS) identifies the six compressed files. Pandas reads them directly. |
| [august_status.csv](input/august_status.csv) and [capacities.json](input/capacities.json) | Actual station counts at five-minute boundaries and the dock capacity for each selected station. [fetch_status.py](fetch_status.py) can refresh the monthly readings. The full build uses the bundled copies. |
| [raw_week/](input/raw_week/), [week_minute_counts.csv](input/week_minute_counts.csv), [week_events_17_21.csv](input/week_events_17_21.csv) | Archived station responses by station ID and UTC date, minute-level inventory, and ordered pickup/return events for the August 17–21 sensitivity checks. The archive includes August 22 UTC to cover Friday evening in New York. |
| [optimize_period.py](optimize_period.py) and [block_check.py](block_check.py) | Hold out each of the five weekdays in turn. The first tests steps from 1 to 15 minutes on common half-hour targets. The second compares two versus four blocks. [Individual forecasts](results/period_heldout_details.csv) · [Step comparison](results/period_heldout_comparison.csv) · [Block comparison](results/week_block_check.csv). |
| [main.py](main.py), [prepare.py](prepare.py), [stations.py](stations.py), [openings.py](openings.py), [destinations.py](destinations.py) | The batch workflow runs preparation, the six station models, the citywide pickup model, the opening-inventory comparison, and the time checks. Preparation creates temporary station-event, route and station-name files. The validated outputs listed above are saved in [results/](results/). |
| [figures.py](figures.py), [report.py](report.py), [authors.txt](authors.txt) | The first draws the figures from saved data. The second writes the numerical tables, inserts the author names and compiles the PDF. The narrative, equations and interpretations are edited in [the LaTeX source](report/Citi_Bike_report.tex). |
| [report/figures/](report/figures/) | Five figures in report order: ride durations, observed station counts, transition matrices, stationary distributions and simulated shifts. The observed-count figure is named `observed_mornings.png` and covers both blocks. |
| [report/tables/](report/tables/) | Generated LaTeX fragments. `authors` supplies the byline. `warmup` and `short_rides` cover p. 1. `stations`, `pier_intervals`, `matrix` and `stationary` cover pp. 2–5. `simulation`, `transfer`, `validation` and `destinations` cover pp. 6–8. |
| [predict.py](predict.py), [destination_finder.html](destination_finder.html), [lookup_template.html](lookup_template.html) | The command-line tool queries the saved station matrices or the [destination lookup](results/destination_lookup.json.gz). Download and open the finder locally for a point-and-click destination query. Its template and fitted lookup are combined by `make_lookup_page` in [destinations.py](destinations.py). |
| [CLAUDE.md](CLAUDE.md), [original project discussion](context/citi-bike.md), [assignment](context/assignment.pdf) | A short guide to the final modeling decisions, the supplied conversation export preserved in full, and the questions that motivated the work. |
| [requirements.txt](requirements.txt), [.gitignore](.gitignore), [LICENSE](LICENSE) | Python dependencies, local files excluded from version control, and the repository’s existing Apache license. Citi Bike’s published terms apply to its data. [Data sharing policy](https://citibikenyc.com/data-sharing-policy). |

## Run from a fresh clone

Use Python 3.11. From the repository root, install the dependencies once. The following shell commands work on macOS and Linux.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m jupyterlab
```

Open either notebook and run its cells from the top. To build the PDF, install Tectonic or pdfLaTeX. Pick the command that matches the change you made.

| Task | Command from the repository root |
|---|---|
| Rebuild the analysis, numerical tables, figures, destination finder and PDF from the bundled data | `python main.py` |
| Rebuild figures, tables and the PDF from saved results | `python main.py --report-only` |
| Compile an edit to the report text using the existing figures and tables | `(cd report && tectonic --outdir .. Citi_Bike_report.tex)` |
| Query empty-station risk five minutes after observing one bike | `python predict.py inventory --station 6233.04 --at 2026-08-03T19:50 --bikes 1 --minutes 5` |
| Rank return stations for a weekday pickup near Penn Station | `python predict.py destination --station 6331.01 --at 2026-08-24T08:00` |

The build writes the finished [PDF](Citi_Bike_report.pdf) at the root. Running the notebooks updates their displayed outputs when saved. To use an extracted copy of the [published August data](https://s3.amazonaws.com/tripdata/202608-citibike-tripdata.zip), pass its folder to `main.py --data-dir` or set `CITIBIKE_DATA_DIR` before launching Jupyter. Times throughout the analysis are local to New York. See the [operator’s data description](https://citibikenyc.com/system-data) and the [inventory archive](https://github.com/hudcostreets/ctbk.dev) for source details.
