# Statistical batch results

The evaluation command captures each scenario, input condition and seed once.
Immediate processing, the available-groups policy and each cycle setting
process that same input and use the common one-second publication grid. A
command covers one scenario. A batch can include one input condition or several
conditions applied to the same seed list.

For the 915-second Cartagena study, use the [reproduction guide](REPRODUCIBILIDAD.md)
and its separate scenario and arguments. The bundled scenarios below are
shorter examples.

## Review a plan in Windows

Open `run_app.bat` and choose **Tools → Experimental campaign…**.
Select the scenario, a new output folder, conditions and seeds. Check the plan
before starting. **Pause after active captures** keeps completed work. Resume
from the original folder. For mixed retention choose compact publication states
and put the relevant seeds in the full seed exceptions. See [retention profiles](COMPACT.md).

To save a plan to a new file without capturing anything, follow the
[source instructions](#run-a-batch-from-source) below and
use `--describe-condition --plan-file plan.json`. Add `--check-workers` for a process check.
Use an absolute path for the scenario, plan and batch when launching from another directory.
For statistics, select `campaign-summary.json` in **Open campaign… → Aggregate results…**.
Use **Retained states…** with the same manifest for re-evaluation. See [Campaign analysis](CAMPAIGN_ANALYSIS.md).

## Run a batch from source

For source development on Windows, install Python 3.14 and prepare the environment
from the repository root.

```powershell
py -3.14 -m venv .venv
$python = '.\.venv\Scripts\python.exe'
& $python -m pip install -r requirements.txt -c constraints-windows.txt
$scenario = '.\scenarios\Examples\fast_target_demonstration.json'
$evaluate = '.\evaluation\evaluate.py'
$batch = '.\results\example-batch'

& $python -B $evaluate $scenario --seeds 41:42 --capture-rate 10 --group-wait 0.52 --cycles 1 2 5 10 --statistics-only --keep-sqlite 41:baseline --output $batch
```

The bundled scenario in this example lasts 60 simulated seconds. The command
captures two seeds under the base condition, replays all six variants for each, and keeps seed 41's
complete SQLite. The evaluator selects the number of workers automatically
and writes the consolidated series, tables and figures in the batch folder.
Choose a new output directory for a new run. Specify an
absolute path to use a directory outside the checkout.

| Option | Effect |
| --- | --- |
| Scenario JSON | Supply a packaged example or a scenario you created in the Simulator. |
| `--seeds 41 42` or `--seeds 41:42` | Select individual seeds or inclusive ranges. The scenario seed is used by default. |
| `--condition SPEC` | Select `baseline` or a control in the form `name=value`. Repeat the option to include several conditions in one full batch. |
| `--cycles 1 2 5 10` | Select distinct cycle periods in seconds, all with phase zero. These four periods are the default. One Immediate and one available-groups variant are also evaluated. |
| `--group-wait 0.52` | Set the available-groups wait in seconds. The default is 0.52 s. |
| `--capture-rate 10` | Pace the simulated capture. The default is 10×. |
| `--workers N` | Advanced option for a manual limit on concurrent workers. Use `--workers 1` for serial execution. Omit the option for automatic selection. |
| `--output DIRECTORY` | Choose a new output directory, relative to the working directory or absolute. With no destination, the evaluator creates a named subfolder of the default lot directory. |
| `--recordings NAME` | Create a named batch under the default lot directory. |
| `--retention compact`, `full` or `series` | Choose compact publication states (default for new batches), complete recordings or series and summary only. |
| `--statistics-only` and `--keep-sqlite SEED:CONDITION` | Export per-publication series and select any complete recordings to retain. |
| `--describe-condition` | Preview the effective settings and condition IDs. It creates no capture. |
| `--window START:END` | Include an additional summary of that interval in simulated seconds. Repeat for more intervals. |
| `--capture-only` | Store the input and reference without running the variants. |
| `--pilot` | Compare one seed at 1× and 10×, then replay the 10× capture. Use `--baseline SQLITE` to reuse a matching 1× capture. |
| `--resume SQLITE` | Process variants from a stored capture. Add `--retry-variant ID` to retry just one stored variant. The scenario and seed come from the capture. |
| `--resume-batch DIRECTORY` | Continue a full batch from its saved plan and verified condition and seed checkpoints. You may override its worker limit with `--workers N`. |
| `--language es` | Display evaluator help, progress and errors in Spanish. The default is English (`--language en`). Saved field names and status IDs stay the same. |

The evaluator chooses the initial concurrency and its upper bound from the
available CPU and memory and the number of pending jobs. It can adjust
concurrency based on throughput and memory pressure as work completes. A free
worker takes the next pending condition and seed pair from a shared queue.
Each capture stays together with all its variants. With five conditions and
100 seeds, `--workers 10` runs up to ten of the 500 pairs at once. The final CSV
uses scenario order, then condition ID alphabetically with `baseline` first,
numeric seed, variant, and publication time. Variant order is Immediate,
By available groups and then the cycles in ascending period. The summary and
Analysis use the same condition and variant order. For the same inputs, a
serial, parallel or resumed batch writes the same CSV bytes regardless of
completion order.

## Resume an interrupted batch

Continue in the same folder with the saved settings.

```powershell
& $python -B $evaluate --resume-batch $batch
```

Use the same source build and scientific dependencies. Keep `.campaign-work`
until the batch is complete. The evaluator skips verified condition and seed
pairs, retries incomplete pairs and consolidates the result after all
requested work passes verification. A resumed run uses the recorded worker setting unless
`--workers N` overrides it. `batch-execution.json` records worker settings,
observed concurrency and results for each execution attempt.

## Input conditions and command help

Use one of these controls per condition to vary its input. The scenario file
stays intact. When evaluating one condition, you can pass the corresponding
flag directly. For several conditions in one batch, repeat `--condition`
and use the flag name without its leading `--` in each specification. Use
one of these two forms per command. The `--pilot`, `--capture-only` and
single-capture `--resume` workflows continue to use a single condition.

| Control | Effect |
| --- | --- |
| `--radar-noise-scale 2` | Multiply radar range and bearing standard deviations. |
| `--delivery-delay-offset 2` | Add seconds to nominal link delay and to programmed delay windows. |
| `--delivery-jitter-scale 2` | Multiply the configured delay variation amplitude only. |
| `--delivery-delay-scale 2` | Multiply nominal delay, programmed delay and delay variation together. |
| `--channel-loss-scale 2` | Multiply configured channel-loss probabilities. These must remain valid probabilities. |

The bundled integral example has configured channel loss and delay variation.
This command evaluates the same two seeds under the base condition and four
controls that each vary one aspect of the input. All ten condition and seed
pairs share one automatic worker allocation and one results folder.

```powershell
$conditionsScenario = '.\scenarios\Examples\cartagena_evaluacion_integral.json'
& $python -B $evaluate $conditionsScenario --seeds 41:42 --condition baseline --condition radar-noise-scale=2 --condition channel-loss-scale=2 --condition delivery-delay-offset=2 --condition delivery-jitter-scale=2 --statistics-only --keep-sqlite 41:baseline --output .\results\example-conditions
```

```powershell
& $python -B $evaluate $scenario --seeds 41:42 --radar-noise-scale 2 --describe-condition
& $python -B $evaluate $scenario --seeds 41:42 --condition baseline --condition radar-noise-scale=2 --describe-condition
& $python -B $evaluate --language en --help
& $python -B $evaluate --language es --help
```

## Open and export a batch

The default lot directory in a standalone checkout is
`CoastalFusion-data/recordings/Lotes`. See the [user guide](USER_GUIDE.md)
for choosing another application data directory.

A full batch writes `series.csv`, `campaign-summary.json` and the
`tablas-y-figuras` export in the same folder. New batches keep one `.cfc` per capture by default. Choose `--retention full` for all SQLite recordings.
For compact or series retention, repeat `--keep-sqlite SEED:CONDITION` to retain
selected complete recordings alongside the statistical export. To keep one
seed in all requested conditions, use `--keep-sqlite-seed SEED`.
Each selected capture has a SQLite file in place of its compact file. The
`CONDITION` part is the recorded condition ID. Use `baseline` for the
unchanged input condition, and consult `--describe-condition` for the IDs
of controls.

In **Analysis → Open campaign… → Aggregate results…**, select `campaign-summary.json`.
Keep `series.csv` beside it. The two files are read together.
Choose the conditions, variants and seeds in the campaign workspace,
then click **Apply**. Use **⋯ → Chart information** to inspect **Statistics**,
**Observations** and any **Exclusions**. Use **Compose and export…** to
arrange selected charts and save their data, figures and editable settings.
See [Campaign analysis](CAMPAIGN_ANALYSIS.md) and [Figure composition](FIGURE_COMPOSER.md).

The automatic export in `tablas-y-figuras` contains six figures and four tables.

| File | Unit of each result |
|---|---|
| `by-seed.csv` | One variant and seed |
| `by-variant.csv` | One variant across seeds |
| `paired-by-seed.csv` | One contrast within a seed |
| `paired-summary.csv` | One contrast across paired seeds |

Use **Open recording…** with the retained SQLite to inspect the tracks, raw
reports or variant comparison of an individual run.

On the command line, use `analyze-batch BATCH_DIRECTORY --output NEW_DIRECTORY` to write the
updated summary CSVs to a new location when an earlier export already exists.

## Data and method

The series has one row per scenario, condition, seed, variant and instant.
Blank values mark unavailable metrics. Publication and reference availability
distinguish a missing sample from an empty set. The recorded reference IDs
and same-time track matches let the analysis measure continuity, including
matched segments, changes of track ID and returns after a gap.

The batch records the effective policy, publication grid, sensor settings
and GOSPA parameters. The group wait is recorded for available groups and
the cycle period and phase for cycles. These three fields are empty for
immediate processing. The current GOSPA configuration uses
`p = 2`, `c = 100 m` and `alpha = 2`. Total GOSPA is expressed in metres
and the three component costs in square metres for this order. The input
condition preserves radar uncertainty, nominal delay, delay variation and
loss probability for each source.

The seed is the statistical unit. Each variant is first summarised within
each seed. Each paired difference subtracts the reference from the evaluated
variant at the common valid instants for that seed and metric. The
`cycles - available` contrasts are available when the recorded group window,
cycle period and phase match the Analysis reference settings. The
`wait - immediate` contrasts compare each waiting variant with immediate
processing when it is present in the batch.
The `baseline` column in the CSV and **Reference variant** in Analysis
identify the subtracted variant. The number of valid pairs can vary
by metric. AoI means use available ages and the availability proportion is
reported separately.

**Sign convention in the manifest.** The JSON field
`mean_paired_gospa_differences_by_condition` stores available groups minus
cycles. The corresponding `cycles - available` rows in the exported tables
use the opposite sign. For example, C1 minus G in the base condition of the
100-seed Cartagena study is −0.593786 m in `paired-summary.csv` and the
manifest gives +0.593786 m for G minus C1. The comparisons with Immediate
subtract Immediate in both outputs. Read `direction` and `baseline` before
comparing values.

The variant means table reports the sample standard deviation across valid
seed results. The paired summary reports it across the valid differences per
seed. Both use the same units as the metric and leave the value empty with
fewer than two valid seeds or pairs. The two summary CSVs include the
`sample_std` column.

The interval is the two-sided 95% Student t interval for the mean across
seed summaries or paired seed differences. Its half-width is the 0.975
quantile with `n - 1` degrees of freedom times that same sample standard
deviation divided by `sqrt(n)`. A single seed yields a descriptive
result with empty interval bounds. The exported CSV tables retain the values
used for the means, intervals and figures.

## Figure set

The export generates one set in PDF and PNG per scenario, using the same
policy labels and colours throughout. The GOSPA boxplots place all conditions
on a common vertical scale, with one average per seed. The paired plot shows
the mean of the per-seed contrasts and its 95% confidence interval. When both
contrast families are recorded, they appear in separate panels on the same
horizontal scale. A point without whiskers shows the descriptive result of a
single valid pair. A negative GOSPA difference indicates that the evaluated
variant achieved a lower mean GOSPA than its reference.

The component plot stacks the mean costs of localisation, omissions and false
tracks in m² for the current order. Each segment is the mean of the per-seed
component averages. The height is their sum, so it is on the cost scale of
GOSPA² rather than the square of the mean total GOSPA.

AoI and availability are separate figures. AoI is averaged on publications
that report the attribute age. Availability is the fraction of recorded
publications with at least one confirmed track carrying the relevant origin,
averaged across seeds. An old attribute with a recorded age is available under
this definition. A blank age contributes to unavailability, and a missing
publication falls outside the denominator.

The temporal example uses the smallest completed seed from the base condition
when present. It shows the recorded publications for immediate processing
when available, available groups, and the shortest and longest recorded cycles.
The example's condition, seed and time
window are registered in `method.json`. To focus on an interval, export to a
new path with `--time-window START END`, in logical publication seconds.

```powershell
& $python -B .\main.py analyze-batch $batch --output .\results\example-detail --time-window 15 40
```
