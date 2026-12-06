# EDITH Sample Data Provenance (Protocol 10)

All files in `data/` and `data/set2/` are **100% synthetic** construction procurement documents authored specifically for the Kaya AI Grand Challenge (Track 01, Challenge 1.2) to demonstrate EDITH without using any proprietary or confidential project data.

## Set 1: Oakridge Medical Office Building — HVAC RTU Package (CSI Div 23)
- `bid_apex.txt`, `bid_summit.txt`, `bid_crestline.txt`: Synthetic vendor quotes for two 25-ton packaged rooftop units. Each quote intentionally includes at least one hidden exclusion (e.g., crane rigging, BMS BACnet integration, factory witness testing, seismic stamp) to test bid leveling.
- `spec_237413.txt`: Synthetic abridged CSI Section 23 74 13 specification covering MERV 13 filtration, BACnet MS/TP & IP controls, ECM fan, disconnect switch, hail guards, and 5-year compressor warranty.
- `submittal_apex.txt`: Synthetic equipment submittal for Apex Mechanical Corp containing two intentional deviations from `spec_237413.txt` (Modbus RTU instead of BACnet; hail guards omitted).
- `schedule.csv`: Synthetic 5-row critical-path milestone schedule in CSV format.
- `po_draft.txt`: Synthetic draft Purchase Order for Apex Mechanical Corp with a 10–12 week ARO delivery window that slips past the `schedule.csv` need-by date (`2027-02-10`), triggering delivery risk detection.

## Set 2: Harborview Data Annex — Standby Generator Package (CSI Div 26)
Created as a completely independent domain/equipment test set (Protocol 6) to verify that specialists generalize to unseen inputs without hardcoded answers:
- `set2/bid_voltaic.txt`, `set2/bid_ironclad.txt`, `set2/bid_meridian.txt`: Synthetic vendor quotes for a 500 kW diesel standby generator, each with distinct exclusions.
- `set2/spec_263213.txt`: Synthetic CSI Section 26 32 13 specification (EPA Tier 4 Final, 48-hr UL 142 fuel tank, NEMA 3R 72 dBA, 4-hr onsite load bank test, NFPA 110 annunciator).
- `set2/submittal_voltaic.txt`: Synthetic submittal with two intentional deviations (Tier 2 instead of Tier 4 Final; onsite 4-hr load bank test excluded).
- `set2/schedule.csv`: Synthetic 4-row milestone schedule.
- `set2/po_draft.txt`: Synthetic draft PO for Voltaic Power Solutions with a 14–16 week ARO window slipping past the `2027-03-03` need-by date.

## Wiring
`inputs.json` maps `set1` and `set2` file paths to the three MCP specialists (`bid_leveling`, `spec_compliance`, `delivery_risk`).
