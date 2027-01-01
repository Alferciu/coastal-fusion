# Geographic origin and local approximation

## Creating and reopening scenarios

A new scenario starts empty and allows map navigation. Before starting the
first object creation, including opening the form with F5, or saving the empty
scenario, the application sets the local reference to the visible geographic
centre of the map. That point establishes ENU `(0, 0)` with zero origin height.
The reference is set only once. Opening the form alone does not create a vessel.

The JSON stores `origin_latitude`, `origin_longitude` and `origin_height`.
Loading an existing scenario uses its saved origin without prompting again.
A scenario that already contains objects keeps its origin. Create a new
scenario to choose a different origin. Panning, zooming or fitting the map
leaves the origin and physical positions unchanged. Until the reference is
set, the empty view's transformation is used only for navigation.

## What ENU represents

Tracking uses the local horizontal plane. The WGS84/ECEF/ENU conversion
uses `pymap3d`. In this plane, `Up = 0`. The ellipsoidal height from the inverse
transformation preserves a horizontal position during an editing round trip.
This height is derived geometrically. AIS sensors do not measure it.

The [PROJ topocentric definition](https://proj.org/en/stable/operations/conversions/topocentric.html)
describes a three-dimensional frame tangent to the ellipsoid and fixed to a
specific origin. A Euclidean distance in its plane generally differs from
the distance along the WGS84 surface. The difference grows with the extent
and also depends on the location and pairs of points considered.

## Geographic extent check

The editor compares planar distances with WGS84 geodesic distances using
`pymap3d.vincenty.vdist` from the installed dependency. It checks the origin,
initial sensor and vessel positions and prepared route points, using pairs
from the origin and the sensors. It displays the pair with the largest
difference between the two distances.

The warning appears when the difference reaches the smallest nominal standard
deviation enabled for AIS position or radar range. This criterion reflects
the project's sensitivity to its configured uncertainty. It provides neither
a universal physical maximum distance nor a statistical bound or a certificate
of validity. The warning is advisory and places no distance restriction on
the scenario. It does not correct measurements or change the filter. With no
enabled kinematic sensor, the editor shows the comparison without assuming
an uncertainty to compare it with.

The comparison covers the prepared geometry only. It does not guarantee
where a vessel will go if it continues sailing indefinitely, and excludes
terrain, occlusion and propagation. A local scenario has a fixed origin.
Coverage by the atlas does not turn the entire peninsula into one tracking
scenario.

As an independent check, at the WGS84 equator the surface distance from
the origin to a point `E` metres east along the tangent is `a * atan(E/a)`,
where the equatorial semi-major axis is `a = 6378137 m`.

| Planar distance | Planar distance minus surface distance |
|---|---:|
| 1 km | approximately 0.0082 mm |
| 10 km | approximately 8.194 mm |
| 100 km | approximately 8.1927 m |
| 1 000 km | approximately 8 075.138 m |

These are geometric examples. They establish no approved radii for all
scenarios. For the prepared Cartagena positions and routes, the computed
maximum is about 0.18 mm, below the smallest nominal standard deviation
of 8 m, so the warning stays off. The
[pymap3d authors](https://github.com/geospace-code/pymap3d) document how
geodesics are defined and used. The numerical test compares the function
with the equatorial expression to within 0.002 mm. The figures describe the
model and do not establish the map's physical accuracy.

## Orientation and coverage

Orientation follows true north. North is 0°, east 90°, south 180° and west
270°, increasing clockwise. The angular width is centred on that direction.
With 360°, coverage is omnidirectional. Existing profiles are unchanged.

The editor shows the endpoints of the sector. For example, an orientation
of 225° and an angular width of 270° cover from 90° to 0° clockwise. The
sector between 0° and 90° is outside coverage, except for the boundary
directions as determined by the implemented geometric comparison. This
restricts simulated detections without turning off a physical transmitter
or exchanging SAPIENT tasks or acknowledgements. Remote control of
transmission remains outside the current application.

## Offline cartography

The atlas includes the Iberian Peninsula, the Balearic Islands, the Canary
Islands and the North African enclaves and islands within the WGS84 rectangle
`[-18.5, 27.4, 5.0, 44.5]`. Moving between areas changes only the map view.
The atlas is queried locally and provides visual context. Layers vary in
date and detail and are excluded from the detection, collision and
occlusion models.

| Layer | File and provenance |
|---|---|
| Spanish coastline, shoreline constructions and port areas | `iberia.sqlite`, IGN/SCNE, CC BY 4.0. |
| Mainland Portuguese coastline | `iberia.sqlite`, DGT, CC BY 4.0. |
| Land at overview scales | `iberia.sqlite`, Natural Earth 1:10,000,000, public domain. |
| Lisbon piers and breakwaters | `lisbon_structures.geojson.gz`, 446 OpenStreetMap ways in a separate layer, ODbL 1.0. |

The attribution identifies the derivative work and credits OpenStreetMap
when its layer is displayed. **Help → Map credits and licences…** links to the
sources. The atlas inventories record URLs, hashes and transformations. The
supplement preserves the original identifiers.
[Package notice and licences](../assets/maps/NOTICE.txt) ·
[IGN, DGT and Natural Earth inventory](../assets/maps/IBERIA_SOURCES.json) ·
[OpenStreetMap inventory](../assets/maps/OSM_LISBON_SOURCE.json)

The simplification tolerances of 2, 20, 200 and 1,500 m apply to drawing.
The scales declared by the providers apply to the cartographic dataset.

To regenerate the data, use the [preparation scripts](../scripts/) with the
retained original pages, or explicitly download from the public sources.
The manifests record source URLs and hashes. A later download may return
updated cartography.

## Checks

The [geographic origin tests](../tests/maps/test_geographic_origin_workflow.py)
cover the local frame, persistence and sector orientation. The
[editing tests](../tests/maps/test_map_editor_geometry.py) check scenario saving
and preservation of the loaded data.
