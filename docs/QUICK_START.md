# Getting started with Coastal Fusion 0.6.6

[Español](INICIO_RAPIDO.md)

**Windows x64.** [Set up the Python environment](../README.en.md#run-from-source) and open `run_app.bat` in the project folder. Select English under **Settings → Language**. **F1** opens Help and **Ctrl+F** searches it. The included scenarios and maps work offline.

Presentation settings offer **WGS84**, **local ENU** and **UTM**.

### Choose where to start

| What you have | Start here | What you can do |
|---|---|---|
| Just the application | [A. Simulation](#a-open-a-scenario-and-run-the-simulation) | Make a recording and inspect live tracks. |
| The optional `CoastalFusion-0.6.6-Cartagena-6200.zip` | [D. Recording](#d-open-the-recording) | Inspect reports for the support vessel, track histories at the crossing and two charts. |
| The optional `CoastalFusion-0.6.6-examples-cfc.zip` | [F. Comparison](#f-compare-policies-in-a-campaign) | Compare two seeds and several policies without running a batch. |
| Open charts | [G. Composition](#g-compose-a-figure-with-a-map-and-charts) and [H. Saving](#h-save-and-reopen-the-figure) | Add an arrow, insert a recording map and restore your layout. |

Extract the example ZIP you want to use. Keep the extracted files so you can reopen your figures.

### Which Cartagena scenario?

| Scenario | Duration | Purpose |
|---|---:|---|
| `cartagena_demonstration.json` | 180 s | Bundled six-vessel demonstration, seed 42. |
| `cartagena_evaluacion_integral.json` | 290 s | Bundled four-vessel exercise, seed 6017. Used in A–C. |
| `cartagena_evaluacion_definitiva.json` | 915 s | Full experimental scenario. The baseline recording for seed 6200 and the compact captures for seeds 6201 and 6202 come from this scenario. |

Changing the seed of a short example preserves its duration and routes. To inspect the events in the full experiment, open the 6200 recording. The scenario JSON alone describes the plan for the exercise.

## A. Open a scenario and run the simulation

1. With reception and simulation stopped, go to **Simulator**. Choose **Cartagena · evaluación integral**. If it is missing, choose **Open another scenario…** and look for `scenarios/Examples/cartagena_evaluacion_integral.json` in the project folder.
2. Keep **Defined duration** and clear **Repeat scenario**. Enable **Test mode** and select **2×** to allow time for inspection. The clock shows simulation time. There is no need to save the scenario.
3. In **Surveillance console**, open **Settings → Advanced Console settings…** if you want to specify a policy. Select **By available groups** with a wait of 0.52 s. Click **Activate reception**.
4. Return to **Simulator** and click **Start**. Check that time advances. In test mode the recording starts with the exercise.

## B. Follow the vessels in the Console

Return to **Surveillance console**. Watch the incoming sensor reports and wait for several publications. Press **A** on the map to fit the view. Enable **Show simulated reality** to compare estimated positions with reference objects. This layer only affects the display.

A publication can contain both candidates and confirmed tracks. A track in prediction or LOST may still have a published position. Press **F6** to pause when you see a track you want to inspect.

## C. Inspect a track and its reports

1. Select a track on the map. Under **Inspector → Summary**, note its identifier, status and position age. Compare that age with AIS identity or EO/IR classification age where available.
2. Under **Reports**, double-click a row or press Enter. Compare **Observation** (measurement time), **Reception** (complete arrival) and **Incorporation** (use by the tracker if accepted). **View original message…** shows the SAPIENT content where available.
3. Press **F6** to resume. Let the scenario finish and click **Stop reception** in the Console. Wait for the recording to close and GOSPA to be saved. If you stop only the producer, track maintenance continues.

## D. Open the recording

Under **Analysis → Open recording…**, select the closed `.sqlite` file from the exercise. In a standalone source checkout the default folder is `CoastalFusion-data/recordings/Individuales` in the project directory. Check **Settings → Recordings and storage…** if you chose another location.

For the 6200 example, choose the extracted `.sqlite`. On narrow screens the open buttons are shortened to **Recording…**, **Compact…**, **Campaign…** and **Figure…**. Use the slider to find a publication with several tracks, for instance around **01:00**. Keep playback paused. **Tables** lets you check recorded reports and events. A received report may still be awaiting incorporation.

| Goal | Option in Analysis | Input |
|---|---|---|
| View maps, reports and timelines for a run | **Open recording…** | Full SQLite |
| Examine published states without original messages | **Open compact capture…** | One `.cfc` in the campaign view |
| Compare published series, including runs without retained states | **Open campaign… → Aggregate results…** | One or more `campaign-summary.json` files, each alongside its `series.csv` |
| Recalculate assignments from stored positions | **Open campaign… → Retained states…** | One manifest and its SQLite or CFC files. Only runs with states are included. |
| Pick specific captures | **Open campaign… → Compare captures…** | Compatible SQLite or CFC files. Include each run only once. |

## E. Plot GOSPA and age of information

For existing charts choose **⋯ → Configure** in each header and confirm with **Apply**. For a new chart use **+ Chart** and confirm with **Add**.

1. Choose **GOSPA → GOSPA over time**. Select the available policy and keep the full interval. The curve measures the discrepancy in metres between the reference set and confirmed estimates. A publication without available reference data remains unevaluated.
2. Choose **Age of information (AoI) → AoI over time**. Select **Joint position** and **By estimated track**. Under **Data selection** keep the default track states. Under **Display**, enable **Mean of selected**. To inspect individual contributions, also enable **Individual series** and **Show contributors**.
3. Compare the curves at your chosen instant. AoI measures elapsed seconds since observation. The mean may decrease when an old track leaves the population. Check the count before attributing a decrease to an update.

**Explore further.** For one track and one attribute, enable **Reconstruct between publications** if enough history is available. The line changes when a measurement with a new origin is incorporated. The published points retain their values and statistical weight. To inspect rejection or expiry, use **+ Chart → Timeline** and choose **Report processing** or **Track life cycle**.

**Optional check with 6200.** Select Available groups with a 0.52 s wait. Plot individual AoI for **TR002**, the support vessel, with **EO/IR classification** over 55 to 62 s. At 59 s the last incorporated observation is from 51 s and the published age is 8 s. The measurement from 58 s arrives at 58.746 s and is incorporated at 59.266 s, rounded to milliseconds. The next publication, at 60 s, shows an age of **2 s**. The classification evidence has been refreshed. You can point to this sample with the arrow in G.

## F. Compare policies in a campaign

### Compare two compact captures without running a batch

1. Under **Analysis → Open campaign… → Compare captures…**, select the `.cfc` files for both 6201 and 6202 together. To explore just one, use **Open compact capture…**.
2. Choose **+ Chart → GOSPA → Time series**. Under **Data selection** select both baseline seeds, Immediate and Available groups. Try cycles of 1, 2, 5 and 10 s too. Under **Representation** enable **Mean** and **Individual seeds**. Click **Apply**.
3. Try **+ Chart → Age of information (AoI) → Time series**. Compare position values with **Contributors** and **Availability**. Under **⋯ → Chart information** check statistics, observations and exclusions.

The two compact captures support new cutoffs and object subsets using their published positions. The mean at each instant gives equal weight to each seed with a value. These two runs under a single condition are practice data. Reports between publications require a full SQLite recording. Results across 100 seeds require that campaign’s series.

### Set up your own batch, optionally

This plan uses the 60 s fast-target scenario. If you already have a batch, choose **Analysis → Open campaign… → Aggregate results…**, select `campaign-summary.json` and apply steps 2 and 3 above to its seeds.

1. Under **Tools → Experimental campaign…**, choose **New batch** and a destination folder that does not yet exist. In **Scenario JSON** choose `fast_target_demonstration.json` in the examples folder.
2. Enter `41:42` under **Seed selection**. Keep `baseline` and use **Add condition** to add **Radar noise ×** with a factor of `2`. Keep cycle periods `1 2 5 10`, group wait `0.52` and capture rate `10`.
3. Choose **Compact publication states** and enter `41` in **Full seeds (all conditions)**. **Check plan** should show four captures, six variants per capture, two full recordings and two compact files. This only checks the plan. To generate the example click **Start batch**, confirm and wait for completion. Keep the whole folder.

### What each batch retention profile keeps

| Profile | Saved files | What they support |
|---|---|---|
| **Series and summaries** | Manifest and result series | Compare published metrics. Series alone lack the positions needed to change the cutoff. |
| **Compact publication states** | Also a `.cfc` for each compact capture | Inspect positions, ages and pairs at publication times and recalculate assignments. |
| **Full SQLite** | A full recording for each capture alongside the series | Play the map, inspect reports and reconstruct changes between publications where history is available. |

The first two profiles allow full SQLite exceptions. The plan above retains seed 41 in full under both conditions and seed 42 in compact form. **Retained states…** includes states for both. With **Series and summaries** and the same exception, only seed 41 would have positions. **Aggregate results…** would still include both seeds. Keep the folder structure. Two copies of a capture represent one independent run.

### Two questions for campaign charts

**How do policies differ?** Choose **+ Chart → GOSPA → Paired differences**. Set Immediate as **Reference policy** and select Available groups under **Compared policies**. The chart subtracts the reference from the evaluated policy at valid common instants of each capture. It averages within each pair first and then across seeds of the same condition. A negative value favours the evaluated policy. A 95% confidence interval based on so few pairs can be very wide.

**What changes when you evaluate the positions again?** Use the two open compact captures or choose **Retained states…** with your batch manifest. Under **GOSPA → GOSPA by cutoff distance**, compare 50, 100 and 150 m. For a scenario with several objects, such as the Cartagena compact captures, select **Object analysis → GOSPA by object selection**. Check the objects to **include**. The calculation removes unchecked references and their matched estimates, retains residual false tracks and solves the assignment again. The original tracking output remains unchanged.

## G. Compose a figure with a map and charts

### Insert a map into a recording composition

Start from a SQLite recording. Campaign and compact capture charts support composition, annotations and export. To insert a map, open the full recording as the source for the composition.

1. Return to the SQLite file from D using the source selector. With the charts from E open, move playback to the desired publication and click **Compose and export…**. Check GOSPA and AoI under **Included charts**.
2. In the composer, select **+ Add chart → Map and scenario → Analysis map**. Choose the policy first and click **Apply**. Under **Layers** enable **Estimated positions**, **Recorded reference** and **Estimated history**. Under **Trails**, try a **Duration** of 20 s and an **Interval** of 1 s. Apply, frame the scene by scrolling and dragging, then click **Add**.
3. Use the list arrows to move the map above the two charts. Try **One column** and **Align plot areas**. Under **Axes and scales** set the same **Time group** for both curves if their intervals match. Keep their respective units. To adjust the map, select it and use **Map settings… → Apply to map**.
4. With recording 6200 and Available groups, try **01:21** (81 s). Select TR002, TR003 and TR004 and the corresponding reference objects for the support vessel, service launch and fishing boat. Showing the approach is enough. Under **Map settings… → History and vectors · s**, set **Sampling** to control point spacing. Under **Adjust labels** select the item, check **Pin label centre** and specify percentages from the left and top. Confirm with **Apply to map**. Keep the map credits.

### Add an arrow or highlight an interval

Under **Titles → Chart**, select the time plot and click **Annotate…**. For the example in E choose the classification AoI plot for TR002 and **Arrow callout**. Enter `60` for **Time (s)**, `2` for **Source Y** and “Classification refreshed” for **Label**. Move the text using **Δx** and **Δy** in points. Click **OK** and check the arrowhead. For other data use the coordinates of the sample you want to highlight.

| Goal | Choose |
|---|---|
| Read an exact value | **Published sample**. Choose a series and an instant with data. The sample supplies the vertical value. |
| Mark a publication or time range | **Time marker** or **Shaded interval**. Enter simulation seconds and set the end after the start for intervals. |
| Mark an event from a timeline | Include the timeline and choose **Recorded event → Record**. |
| Add a threshold or comment | **Horizontal reference** with a source Y value or **Text** with a time, Y value and label. |

**Also in linked time group** extends time markers, intervals and events to linked plots. To correct a mark, select it and click **Edit…** or **Remove**. Adjust the keys under **Legend → Customize legend…**. Review **Warnings** and check readability at the final size.

## H. Save and reopen the figure

1. Wait for the preview to update. Click **Save configuration…** or press **Ctrl+S** and choose an unused name such as `tracking.json`. Keep the original recording as well.
2. Under **Export**, select **Vector PDF** and **Include CSV data**. Use another unused name such as `tracking-view`. To write a recipe alongside an export, check **Include editable JSON on export**.
3. In **Analysis → Open saved figure…** open `tracking.json`. The recipe stores the method, layout and source fingerprints. You need those sources to rebuild the figure. If they moved, locate the same files when prompted. Check the panels, map time, arrow and units. Save variations under another name.

**Back to charts** returns to the study. **Settings → Resume composition** restores the figure open in that study.

Hover over a disabled option for its explanation. Check the source, available states, interval and selections. For missing curves also check visibility under **Series**. Visibility and emphasis preserve the calculation population. To change it, edit **Data selection** and apply again.

**Repository resources** · [Installation](../README.md) · [User guide](USER_GUIDE.md) · [Cartagena study](REPRODUCIBILIDAD.md) · [Charts](STUDY_WORKSPACE.md) · [Campaigns](CAMPAIGN_ANALYSIS.md) · [Retention](COMPACT.md) · [Maps](FIGURE_MAPS.md) · [Composer](FIGURE_COMPOSER.md) · [Formats](FIGURE_FORMATS.md)
