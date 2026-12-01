# Place boundaries (polygons drawn on the map)

A place (`plant_units` row) has a circle (latitude, longitude, radius_m). It can also have a
**boundary**: a closed outline drawn on the map, stored as a GeoJSON Polygon in
`plant_units.boundary` (`[longitude, latitude]` corners, first corner repeated last).

- **Matching a GPS fix** (`plant_unit_service.find_unit`): a place with a boundary is matched
  by that outline only; a place without one by its circle, as before. A point inside an outline
  wins over any circle. Outlines may not overlap each other, so two outlines never both match.
- **Saving** (`PUT/POST /plant-units/`): the outline must be one closed loop, 3-200 distinct
  corners, no crossing or touching itself, no spikes, at least 25 m2, every corner within
  5 km of the centre. Bad loops give 422 with a sentence; overlapping another active outline
  gives 409. The centre and radius are set from the outline so lists and the circle fallback
  never disagree with the map. An update that leaves `boundary` out keeps it (old clients only
  know circles); `"boundary": null` removes it and the circle is used again.
- **`GET /plant-units/locate?latitude=&longitude=`** says which place a point counts as, for
  checking an outline before staff rely on it.
- Maths is flat-plane metres around the outline's centre (`app/services/geo_polygon.py`, no
  dependencies): far more exact than a phone's GPS at workshop scale.

Not done: a fix whose accuracy circle straddles the edge is treated by its reported point only
(no "unsure" state). Circle-vs-outline overlaps are allowed (the outline wins).
