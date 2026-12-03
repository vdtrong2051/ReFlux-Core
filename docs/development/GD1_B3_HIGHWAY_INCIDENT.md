# GD1-B3 — M04 Túy Loan / QL14B

Functional map L1, based on the user's pinned Geofabrik OSM snapshot. The source anchor is the QL14B/motorway crossing or closest approach; source geometry does not create a connection. Preserve the north approach for the October 2026 reported >4 km queue reference. The actual directed approach extent and right-censoring flag are computed from native edge connectivity. Whole source ways, source IDs, legal turn relation ledger, source hashes, relative elevation assumptions and deterministic render repairs are preserved in the package. QL14B E/W and motorway N/S class-legal fixed probes and at least one real inter-axis approach are required; missing opposite transition is explicitly recorded. Ordinary passenger and truck probes are required, local motorcycle only when permitted. Motorway/ramp class restrictions conservatively implement the ordinary traffic exclusions of Article 25 of Law 36/2024/QH15. No maintenance vehicles modeled. SUMO signal heads are native only; zero heads is permitted when source has no traffic signal.

The `event_metadata.json` and `boundary.geojson` record a hypothetical study area, source anchor, approach path and distance, and reference to historical construction/queue. A simulated departure point is not a verified depot. No incident is actuated in B3. C1 builds B0 demand, C2 implements scenarios and recovery, D1 creates detailed visual environment; absolute terrain/DEM and UAV response remain later tasks. All accepted maps M01–M03 are unchanged; only shared resolver gains an M04 branch and Godot gains a separate B3 automated mode. B3 tests cover permissions, route connectivity, coverage, source restrictions, static geometry, payload, native SUMO and live M04/M02 switching. Main/GD0 unchanged.

Sources:
- https://www.openstreetmap.org/copyright (ODbL 1.0; snapshot and file SHA256 in manifest)
- https://cms.baochinhphu.vn/ubnd-thanh-pho-da-nang-quan-ly-nut-giao-tuy-loan-102250513105126379.htm
- https://moc.gov.vn/vn/Pages/chitiettin.aspx?ChuyenmucID=1184&IDNews=97646
- https://tuoitre.vn/ket-xe-nghiem-trong-tren-cao-toc-hoa-lien-tuy-loan-3-gio-di-chua-duoc-4km-100261010222721687.htm
- https://vbpl.moj.gov.vn/hanam/Pages/vbpq-toanvan.aspx?ItemID=170620
- https://sumo.dlr.de/docs/netconvert.html
