# Template Replacement Log

Total replacements: **226**.

| # | Location | Old text (preview) | Placeholder |
|---|----------|-------------------|-------------|
| 1 | paragraph idx=0 | Structural report of Residence Building of Chatra Bahadur Ramtel  | `{{ project.report_title }}` |
| 2 | paragraph idx=11 | Swarup Engineering Consultancy  | `{{ client.consultant_name }}` |
| 3 | paragraph idx=12 | Dharan-16, Sunsari | `{{ building.location }}` |
| 4 | paragraph idx=195 (sentence template) | The building has three floors made of reinforced concrete frames and filled with | `The building has {{ building.storeys_above_grade }} floors made of {{ building.primary_frame_materia` |
| 5 | paragraph idx=196 (sentence template) | brick walls. Each floor has a height of 3.175 meters. The building is laid out in a rectangular grid | `{{ building.infill_wall_material }} walls. Each floor has a height of {{ building.story_height_m }} ` |
| 6 | paragraph idx=240 (sentence template) | As the building is less than 12 m in height, M20 concrete has been taken for all the structural comp | `As the building is less than 12 m in height, {{ materials.concrete_grade_used }} concrete has been t` |
| 7 | paragraph idx=254 (sentence template) | Steel Grade of Fe500 has been used in the longitudinal and transverse reinforcement. | `Steel Grade of {{ materials.rebar_grade_used }} has been used in the longitudinal and transverse rei` |
| 8 | paragraph idx=288 (sentence template) | The building was modeled using the ETABS 19.0.0 software. ETABS 19.0.0 is a specialized program desi | `The building was modeled using the {{ foundation.modeling_software }} software. {{ foundation.modeli` |
| 9 | paragraph idx=410 (sentence template) | Base shear from ETABS 240.02 kN.  | `Base shear from ETABS {{ modal.base_shear_etabs }} kN.` |
| 10 | paragraph idx=381 |  | `{{ codes.clauses.vertical_force_dist }}` |
| 11 | paragraph idx=414 (sentence template) | k = 1.004 (T = 0.508 s); Cd = 0.1458; V = Cd·W, W taken above Base. Z = 0.35, soil C, I = 1.0, Rμ =  | `k = {{ seismic.distribution_exponent_k }} (T = {{ seismic.design_period_used_s }} s); Cd = {{ seismi` |
| 12 | paragraph idx=425 (sentence template) | As Empirical time period (0.508 sec) is lesser than the Rayleigh time period (0.531 sec), use empiri | `As Empirical time period ({{ modal.empirical_period_s }} sec) is lesser than the Rayleigh time perio` |
| 13 | paragraph idx=397 | Detailed Load Calculations | `{{ codes.clauses.spectral_shape_factor }}` |
| 14 | paragraph idx=397 | Detailed Load Calculations | `{{ codes.clauses.seismic_zoning_factor }}` |
| 15 | paragraph idx=397 | Detailed Load Calculations | `{{ codes.clauses.importance_factor }}` |
| 16 | paragraph idx=443 | As per Clause 3.2.1 of NBC 105:2025, the Equivalent Static Method may be used for all serviceability | `{{ codes.clauses.equivalent_static_method }}` |
| 17 | paragraph idx=443 (sentence template) | As per Clause {{ codes.clauses.equivalent_static_method }} of {{ codes.edition }}, the Equivalent St | `As per Clause {{ codes.clauses.equivalent_static_method }} of {{ codes.edition }}, the Equivalent St` |
| 18 | paragraph idx=460 | NBC105:2025 clause 7.3 states that number of modes to be used in the analysis should be such that th | `{{ codes.clauses.modal_mass_participation }}` |
| 19 | paragraph idx=460 (sentence template) | {{ codes.edition }} clause {{ codes.clauses.modal_mass_participation }} states that number of modes  | `{{ codes.edition }} clause {{ codes.clauses.modal_mass_participation }} states that number of modes ` |
| 20 | paragraph idx=480 (sentence template) | = 1557/ (355*355)*100% =1.24% <4% (Ok) | `= {{ design.column.max_rebar_area_mm2 }}/ ({{ design.column.max_section_width_mm }}*{{ design.column` |
| 21 | paragraph idx=484 (sentence template) | = 1.026%> 1% (Ok) | `= {{ design.column.min_provided_pct }}% > {{ design.column.min_limit_pct }}% ({{ design.column.min_s` |
| 22 | paragraph idx=486 (sentence template) | = 678.584/ (250*355) = 0.764% <2.5% (Ok) | `= {{ design.beam.max_rebar_area_mm2 }}/ ({{ design.beam.max_section_width_mm }}*{{ design.beam.max_s` |
| 23 | paragraph idx=488 (sentence template) | = 0.764% >0.26 % (Ok) | `= {{ design.beam.min_provided_pct }}% >{{ design.beam.min_limit_pct }} % ({{ design.beam.min_status ` |
| 24 | paragraph idx=533 |  | `{{ codes.clauses.serviceability_drift }}` |
| 25 | paragraph idx=565 (sentence template) | 5.6.3 of NBC 105:2077 is applied. The maximum deflection in any story due to the minimum specified d | `{{ codes.clauses.serviceability_drift }} of {{ codes.edition }} is applied. The maximum deflection i` |
| 26 | paragraph idx=591 |  | `{{ codes.clauses.irregularity_general }}` |
| 27 | paragraph idx=623 | As per the clause 5.5.2.1 of NBC 105:2020, torsion irregularity is considered to exist when the maxi | `{{ codes.clauses.torsional_irregularity }}` |
| 28 | paragraph idx=623 (sentence template) | As per the clause {{ codes.clauses.torsional_irregularity }} of {{ codes.edition }}, torsion irregul | `As per the clause {{ codes.clauses.torsional_irregularity }} of {{ codes.edition }}, torsion irregul` |
| 29 | paragraph idx=633 | As per the clause 5.5.1.2, a soft story is the one whose stiffness of the lateral force resisting sy | `{{ codes.clauses.soft_storey }}` |
| 30 | paragraph idx=633 (sentence template) | As per the clause {{ codes.clauses.soft_storey }}, a soft story is the one whose stiffness of the la | `As per the clause {{ codes.clauses.soft_storey }}, a soft story is the one whose stiffness of the la` |
| 31 | paragraph idx=647 | If there is a difference of more than 50% between the effective masses of two consecutive storys, th | `{{ codes.clauses.mass_irregularity }}` |
| 32 | paragraph idx=647 (sentence template) | If there is a difference of more than 50% between the effective masses of two consecutive storys, th | `If there is a difference of more than {{ codes.limits.mass_irregularity_diff_pct }}% between the eff` |
| 33 | paragraph idx=654 | As per the clause 5.5.2.2 of NBC 105:2020, a structure is said to have re-entrant corner irregularit | `{{ codes.clauses.reentrant_corner }}` |
| 34 | paragraph idx=654 (sentence template) | As per the clause {{ codes.clauses.reentrant_corner }} of {{ codes.edition }}, a structure is said t | `As per the clause {{ codes.clauses.reentrant_corner }} of {{ codes.edition }}, a structure is said t` |
| 35 | paragraph idx=662 | If the diaphragm of a building has a cutout or open area greater than 50% of the gross enclosed diap | `{{ codes.clauses.diaphragm_discontinuity }}` |
| 36 | paragraph idx=662 (sentence template) | If the diaphragm of a building has a cutout or open area greater than 50% of the gross enclosed diap | `If the diaphragm of a building has a cutout or open area greater than {{ codes.limits.diaphragm_open` |
| 37 | paragraph idx=610 |  | `{{ codes.clauses.in_plane_discontinuity }}` |
| 38 | paragraph idx=640 | As per the clause 5.5.1.4 of NBC 105:2020, if there is an in-plane offset of a vertical seismic forc | `{{ codes.clauses.out_of_plane_offset }}` |
| 39 | paragraph idx=286 | the foundation is assumed to be fixed. | `{{ foundation.support_condition }}` |
| 40 | paragraph idx=638 | No soft stoy is observed in the building. | `{{ analysis.soft_storey_result }}` |
| 41 | paragraph idx=651 | No mass irregularity is seen as the stories are nearly identical. | `{{ analysis.mass_irregularity_result }}` |
| 42 | paragraph idx=40 | Er. Anij Bhandari | `{{ designer.name }}` |
| 43 | paragraph idx=41 | NEC No.13925 Civil “A” Category | `{{ designer.nec_no }}` |
| 44 | caption idx=411 (partial) | Table 9:  Vertical distribution of ULS seismic forces (NBC 105:2025 Cl. 6.3) | `Table 9:  Vertical distribution of ULS seismic forces ({{ codes.edition }} Cl. {{ codes.clauses.vert` |
| 45 | caption idx=435 (partial) | Table 12: Seismic design parameters for the RC moment resisting frame in Damak (NBC 105:2025). | `Table 12: Seismic design parameters for the RC moment resisting frame in {{ building.location }} ({{` |
| 46 | style override for analysis.mass_irregularity_result | style: Heading4 | `style: BodyText` |
| 47 | table T0 cell (1,2) | Mr. Chatra Bahadur Ramtel | `{{ client.owner_name }}` |
| 48 | table T0 cell (2,2) | Damak | `{{ building.location }}` |
| 49 | table T0 cell (3,2) | Residential | `{{ building.occupancy_class }}` |
| 50 | table T0 cell (4,2) | Mr. Anij Bhandari | `{{ client.designer_name }}` |
| 51 | table T0 cell (5,2) | 13925 ”Civil A” | `{{ client.designer_nec_reg }}` |
| 52 | table T0 cell (6,2) | 9862123845 | `{{ client.designer_contact }}` |
| 53 | table T0 cell (7,2) | Swarup Engineering Consultancy | `{{ client.consultant_name }}` |
| 54 | table T0 cell (8,2) | 123 | `{{ client.municipality_reg }}` |
| 55 | table T0 cell (9,2) | 2026/11/24 | `{{ client.application_date }}` |
| 56 | table T2 cell (0,2) | Damak | `{{ building.location }}` |
| 57 | table T2 cell (1,2) | 3 | `{{ building.storeys_count_numeric }}` |
| 58 | table T2 cell (2,2) | 3 | `{{ building.num_storeys_analysed }}` |
| 59 | table T2 cell (3,2) | 0 | `{{ building.num_basements }}` |
| 60 | table T2 cell (4,2) | 3.175 meters | `{{ building.height_ground_floor_m }} meters` |
| 61 | table T2 cell (5,2) | 3.175 meters | `{{ building.height_typical_floor_m }} meters` |
| 62 | table T2 cell (6,2) | 9.525 meters | `{{ building.total_height_m }} meters` |
| 63 | table T2 cell (7,2) | 9.525 meters | `{{ building.height_period_m }} meters` |
| 64 | table T2 cell (8,2) | Residential Building | `{{ building.occupancy_class }} Building` |
| 65 | table T3 cell (1,1) | 355 mm X 355 mm | `{{ table.elements.col_desc }}` |
| 66 | table T3 cell (1,2) | M20 | `{{ materials.concrete_grade_used }}` |
| 67 | table T3 cell (2,1) | 250 mm X 430 mm | `{{ table.elements.beam_desc }}` |
| 68 | table T3 cell (2,2) | M20 | `{{ materials.concrete_grade_used }}` |
| 69 | table T3 cell (3,1) | 150 mm | `{{ table.elements.stair_desc }}` |
| 70 | table T3 cell (3,2) | M20 | `{{ materials.concrete_grade_used }}` |
| 71 | table T3 cell (4,1) | 125 mm | `{{ table.elements.slab_desc }}` |
| 72 | table T3 cell (4,2) | M20 | `{{ materials.concrete_grade_used }}` |
| 73 | table T3 cell (5,1) | Combined Footing | `{{ table.elements.foundation_desc }}` |
| 74 | table T3 cell (5,2) | M20 | `{{ materials.concrete_grade_used }}` |
| 75 | table T3 cell (5,3) | Soil Bearing Capacity is taken as 120 kN/m2 | `{{ foundation.soil_bearing }}` |
| 76 | table T4 cell (0,2) | Moment Resisting Frames | `{{ structural.system_type_generic }}` |
| 77 | table T4 cell (1,2) | Combined Footing | `{{ foundation.type }}` |
| 78 | table T4 cell (2,2) | Conventional | `{{ slab.type }}` |
| 79 | table T8 cell (0,5) | 9.525 | `{{ building.total_height_m }}` |
| 80 | table T8 cell (1,1) | Moment Resisting Concrete Frame | `{{ structural.system_type_period_category }}` |
| 81 | table T8 cell (2,1) | 0.075 | `{{ seismic.time_coefficient_kt }}` |
| 82 | table T8 cell (3,4) | 0.407 | `{{ modal.empirical_period_unamplified_s }}` |
| 83 | table T8 cell (5,3) | 0.508 | `{{ modal.empirical_period_s }}` |
| 84 | table T12 cell (0,2) | 0.508 | `{{ modal.empirical_period_s }}` |
| 85 | table T12 cell (2,2) | Very Soft Soil | `{{ seismic.site_soil_category }}` |
| 86 | table T12 cell (3,3) | 1 | `{{ seismic.tc }}` |
| 87 | table T12 cell (4,2) | C | `{{ seismic.soil_class }}` |
| 88 | table T12 cell (5,1) | 2.5 | `{{ seismic.alpha }}` |
| 89 | table T12 cell (6,2) | 2.50 | `{{ seismic.spectral_shape_factor_cht }}` |
| 90 | table T12 cell (7,1) | Damak | `{{ building.location }}` |
| 91 | table T12 cell (7,3) | 0.35 | `{{ seismic.zone_factor_z }}` |
| 92 | table T12 cell (8,2) | Ordinary Structures | `{{ seismic.structural_type }}` |
| 93 | table T12 cell (9,2) | 1 | `{{ seismic.importance_factor_i_table }}` |
| 94 | table T12 cell (10,3) | 0.875 | `{{ seismic.elastic_site_spectra_c }}` |
| 95 | table T12 cell (11,3) | 0.175 | `{{ seismic.elastic_site_spectra_cs }}` |
| 96 | table T12 cell (13,3) | Reinforced Concrete Moment Resisting Frame | `{{ structural.system_type_table_5_2 }}` |
| 97 | table T12 cell (14,3) | 4 | `{{ seismic.response_modification_factor_rmu }}` |
| 98 | table T13 cell (0,1) | 1.5 | `{{ design.overstrength_ultimate }}` |
| 99 | table T13 cell (1,1) | 1.25 | `{{ design.overstrength_serviceability }}` |
| 100 | table T13 cell (2,1) | 0.146 | `{{ seismic.hsc_uls }}` |
| 101 | table T13 cell (3,1) | 0.140 | `{{ seismic.hsc_sls }}` |
| 102 | table T16 cell (1,1) | Continuous | `{{ table.design.beam_boundary }}` |
| 103 | table T16 cell (2,1) | 4191 mm | `{{ table.design.beam_effective_span }}` |
| 104 | table T16 cell (3,1) | 430 mm | `{{ table.design.beam_overall_depth }}` |
| 105 | table T16 cell (4,1) | 395 mm | `{{ table.design.beam_effective_depth }}` |
| 106 | table T16 cell (5,1) | 26 | `{{ table.design.beam_basic_ld_ratio }}` |
| 107 | table T16 cell (6,1) | 186 mm² | `{{ table.design.beam_ast_req }}` |
| 108 | table T16 cell (7,1) | 226 mm² | `{{ table.design.beam_ast_prov }}` |
| 109 | table T16 cell (8,1) | 0.229 % | `{{ table.design.beam_pt }}` |
| 110 | table T16 cell (9,1) | 239 N/mm² | `{{ table.design.beam_fs }}` |
| 111 | table T16 cell (10,1) | ≈ 1.68 | `{{ table.design.beam_mod_factor }}` |
| 112 | table T16 cell (11,1) | 43.7 | `{{ table.design.beam_permissible_ld }}` |
| 113 | table T16 cell (12,1) | 10.61 | `{{ table.design.beam_provided_ld }}` |
| 114 | table T16 cell (13,1) | 10.61 < 43.7, OK | `{{ table.design.beam_check_result }}` |
| 115 | table T16 cell (4,0) | Effective depth, d = D − d_cb = 430 − 35 | `{{ table.design.beam_item_d }}` |
| 116 | table T16 cell (5,0) | Basic L/d ratio (Cl. 23.2.1, continuous) | `{{ table.design.beam_item_basic }}` |
| 117 | table T16 cell (6,0) | Ast,req (bottom, ETABS) | `{{ table.design.beam_item_ast_req }}` |
| 118 | table T16 cell (7,0) | Ast,prov (2-12φ) | `{{ table.design.beam_item_ast_prov }}` |
| 119 | table T16 cell (8,0) | % Tension reinforcement provided, pt = 100·Ast,prov/(b·d) =  | `{{ table.design.beam_item_pt }}` |
| 120 | table T16 cell (9,0) | fs = 0.58 · fy · (Ast,req / Ast,prov) = 0.58 × 500 × (186/22 | `{{ table.design.beam_item_fs }}` |
| 121 | table T16 cell (10,0) | Modification factor, from Fig. 4 IS 456 (pt = 0.229 %, fs =  | `{{ table.design.beam_item_mod }}` |
| 122 | table T16 cell (11,0) | Permissible L/d = 26 × 1.68 | `{{ table.design.beam_item_perm }}` |
| 123 | table T16 cell (12,0) | Provided L/d = 4191 / 395 | `{{ table.design.beam_item_prov }}` |
| 124 | table T6 cell (3,1) | 20.400 | `{{ table.loads.load_assessment.plaster_uw }}` |
| 125 | table T6 cell (4,1) | 18.850 | `{{ table.loads.load_assessment.brick_uw }}` |
| 126 | table T6 cell (5,1) | 19.625 | `{{ table.loads.load_assessment.avg_uw }}` |
| 127 | table T6 cell (8,1) | 75.5 | `{{ table.loads.load_assessment.shutter_uw }}` |
| 128 | table T6 cell (9,1) | 2.63 | `{{ table.loads.load_assessment.shutter_line }}` |
| 129 | table T6 cell (12,1) | 0.380 | `{{ table.loads.load_assessment.beam_depth }}` |
| 130 | table T6 cell (13,1) | 2.795 | `{{ table.loads.load_assessment.clear_height }}` |
| 131 | table T6 cell (14,1) | 0.737 | `{{ table.loads.load_assessment.parapet_height }}` |
| 132 | table T6 cell (17,3) | 19.2 | `{{ table.loads.load_assessment.wall_350 }}` |
| 133 | table T6 cell (18,3) | 13.7 | `{{ table.loads.load_assessment.wall_250 }}` |
| 134 | table T6 cell (20,3) | 6.9 | `{{ table.loads.load_assessment.wall_125 }}` |
| 135 | table T6 cell (21,3) | 1.81 | `{{ table.loads.load_assessment.parapet }}` |
| 136 | table T6 cell (22,3) | 7.2 | `{{ table.loads.load_assessment.deduct_250 }}` |
| 137 | table T6 cell (23,3) | 4.8 | `{{ table.loads.load_assessment.deduct_125 }}` |
| 138 | table T6 cell (27,1) | 20.400 | `{{ table.loads.load_assessment.mortar_uw }}` |
| 139 | table T6 cell (27,3) | 0.020 | `{{ table.loads.load_assessment.mortar_t }}` |
| 140 | table T6 cell (27,4) | 0.41 | `{{ table.loads.load_assessment.mortar_load }}` |
| 141 | table T6 cell (28,1) | 24.000 | `{{ table.loads.load_assessment.tile_uw }}` |
| 142 | table T6 cell (28,3) | 10.000 | `{{ table.loads.load_assessment.tile_t }}` |
| 143 | table T6 cell (28,4) | 0.240 | `{{ table.loads.load_assessment.tile_load }}` |
| 144 | table T6 cell (31,4) | 1.50 | `{{ table.loads.load_assessment.roof_live }}` |
| 145 | table T6 cell (34,1) | 0.27 | `{{ table.loads.load_assessment.stair_step }}` |
| 146 | table T6 cell (34,2) | 25 | `{{ table.loads.load_assessment.stair_rcc_uw }}` |
| 147 | table T6 cell (34,3) | 7.75 | `{{ table.loads.load_assessment.stair_dl_udl }}` |
| 148 | table T6 cell (34,4) | 12.20 | `{{ table.loads.load_assessment.stair_dl_line }}` |
| 149 | table T6 cell (35,3) | 4 | `{{ table.loads.load_assessment.stair_ll }}` |
| 150 | table T6 cell (35,4) | 6.30 | `{{ table.loads.load_assessment.stair_ll_line }}` |
| 151 | table T6 cell (37,1) | 19.620 | `{{ table.loads.load_assessment.water_tank }}` |
| 152 | table T6 row 19 | For 250 mm Wall  (Rat Trap Bond) \|   \|   \| 10.3 \| KN/M \|   | `(row removed)` |
| 153 | table T15 | [88×8 slab design table] | `{{ figure.design.slab_sheet }} (image placeholder)` |
| 154 | hard-coded clause in paragraph | Ch(t)=Spectral Shape factor as per cl.4.1.2 Z= Seismic Zoning Factor as per 4.1. | `Ch(t)=Spectral Shape factor as per cl.4.1.2 Z= Seismic Zoning Factor as per {{ c` |
| 155 | hard-coded clause in paragraph | For Parallel System (Cl. 3.6.1) | `For Parallel System (Cl. {{ codes.clauses.load_combinations }})` |
| 156 | table T9 footer | [row 5] | `placeholders: ['totals.wi_kg', 'totals.wi_hik', 'totals.fi']` |
| 157 | table T9 (loop) | [6 rows → 5 rows] | `for + template + endfor + 1 footer(s)` |
| 158 | table T10 footer | [row 5] | `placeholders: ['totals.fi', 'totals.fi_di_x', 'totals.wi_di2_x']` |
| 159 | table T10 footer | [row 6] | `placeholders: ['modal.rayleigh_period_x_s']` |
| 160 | table T10 (loop) | [7 rows → 6 rows] | `for + template + endfor + 2 footer(s)` |
| 161 | table T11 footer | [row 5] | `placeholders: ['totals.fi', 'totals.fi_di_y', 'totals.wi_di2_y']` |
| 162 | table T11 footer | [row 6] | `placeholders: ['modal.rayleigh_period_y_s']` |
| 163 | table T11 (loop) | [7 rows → 6 rows] | `for + template + endfor + 2 footer(s)` |
| 164 | table T14 (loop) | [11 rows → 5 rows] | `for + template + endfor + 0 footer(s)` |
| 165 | paragraphs idx=400..409 | Design of Staircases block | `{%p if building.has_staircase %}...{%p endif %}` |
| 166 | T7 slot cover | [picture] Structural Analysis and Design Report | `{{ figure.project.cover }}` |
| 167 | T7 slot cover_figure | [picture]  | `{{ figure.project.report_figure }}` |
| 168 | T7 slot plan | [picture]  | `{{ figure.building.plan_of_building }}` |
| 169 | T7 slot section | [picture]  | `{{ figure.building.section_of_building }}` |
| 170 | T7 slot concrete | [picture] | `table table.t7.concrete_materials` |
| 171 | T7 slot rebar | [picture] | `table table.t7.rebar_materials` |
| 172 | T7 slot eccentricity_sketch | [picture] | `kept: accidental eccentricity sketch (cl. 5.6), the same for every project` |
| 173 | T7 slot eccentricity_plan | [picture] | `kept: accidental eccentricity sketch with Figure 5 caption, the same for every project` |
| 174 | T7 slot frame_loads | [8 paragraphs: pictures and captions] | `group table table.t7.frame_loads` |
| 175 | T7 slot area_dead_loads | [6 paragraphs: pictures and captions] | `group table table.t7.area_dead_loads` |
| 176 | T7 slot area_live_loads | [11 paragraphs: pictures and captions] | `group table table.t7.area_live_loads` |
| 177 | T7 slot load_cases | [picture] | `table table.t7.load_cases` |
| 178 | T7 slot mass_source | [picture] | `table table.t7.mass_source` |
| 179 | T7 slot rayleigh_formula | [picture] | `kept: Rayleigh period formula (eq. 5.1(1)), the same for every project` |
| 180 | T7 slot design_check | [picture]  | `{{ figure.elements.design_for_frames }}` |
| 181 | T7 slot beam_sheet_a | [picture]  | `{{ figure.elements.beams_design }}` |
| 182 | T7 slot beam_sheet_b | [picture]  | `{{ figure.elements.beams_design_b }}` |
| 183 | T7 slot column_sheet_a | [picture]  | `{{ figure.elements.columns_design }}` |
| 184 | T7 slot column_sheet_b | [picture]  | `{{ figure.elements.columns_design_b }}` |
| 185 | T7 slot anchorage | [picture 2] | `kept if materials.ld_table.applies, else {{ materials.ld_table.reason }}` |
| 186 | T7 slot reactions | [2 paragraphs: pictures and captions] | `group table table.t7.support_reactions` |
| 187 | T7 slot foundation_sheet_a | [picture] | `table table.foundation.pads` |
| 188 | T7 slot foundation_sheet_b | [picture] | `table table.foundation.bearing` |
| 189 | T7 slot foundation_sheet_c | [picture] | `table table.foundation.pad_checks` |
| 190 | T7 slot foundation_sheet_d | [picture] | `table table.foundation.property_line` |
| 191 | T7 slot stair_sheet_a | [picture]  | `{{ figure.staircase.design_main }}` |
| 192 | T7 slot stair_sheet_b | [picture]  | `{{ figure.staircase.design_b }}` |
| 193 | T7 slot stair_sheet_c | [picture]  | `{{ figure.staircase.design_c }}` |
| 194 | T7 slot drift_criteria | [picture] | `table table.t7.drift_criteria` |
| 195 | T7 slot uls_displacement | [2 pictures in a table] | `table.t7.uls_displacement_x, table.t7.uls_displacement_y` |
| 196 | T7 slot sls_displacement | [2 pictures in a table] | `table.t7.sls_displacement_x, table.t7.sls_displacement_y` |
| 197 | T7 slot uls_drift | [2 pictures in a table] | `table.t7.uls_drift_x, table.t7.uls_drift_y` |
| 198 | T7 slot sls_drift | [2 pictures in a table] | `table.t7.sls_drift_x, table.t7.sls_drift_y` |
| 199 | T7 slot sls_drift_panel | [picture] | `table table.t7.sls_drift_utilisation` |
| 200 | T7 slot torsion_sketch | [picture] | `kept: definition sketch of torsional irregularity (cl. 5.4.2.1), the same for every project` |
| 201 | T7 slot torsion_panel | [picture] | `table table.t7.torsion` |
| 202 | T7 slot soft_storey_sketch | [picture] | `kept: definition sketch of soft storey (cl. 5.4.1.2), the same for every project` |
| 203 | T7 slot in_plane_sketch | [picture] | `kept: definition sketch, the same for every project` |
| 204 | T7 slot re_entrant_sketch | [picture] | `kept: definition sketch, the same for every project` |
| 205 | T7 slot diaphragm_sketch | [picture] | `kept: definition sketch, the same for every project` |
| 206 | T7 slot out_of_plane_sketch | [picture] | `kept: definition sketch, the same for every project` |
| 207 | T7 slot column_reinforcement | [picture] | `table table.t7.column_reinforcement` |
| 208 | T7 slot beam_schedule | [picture]  | `{{ figure.summary.design }}` |
| 209 | T7 slot footing_schedule | [picture] | `table table.foundation.schedule` |
| 210 | T7 slot member_steel | [16 paragraphs: pictures and captions] | `group table table.t7.member_steel` |
| 211 | T4 text rule | One of the basic virtues of earthquake resistant design of structures is that the structure shall be | `Clause {{ codes.clauses.irregularity_general }} of {{ codes.edition }}` |
| 212 | T4 text rule | When lateral load resisting elements are oriented along mutually orthogonal horizontal directions, t | `clause {{ codes.clauses.load_combinations }} of {{ codes.edition }}` |
| 213 | T4 text rule | According to NBC105:2020, The material should be taken as per Cl.2.1. | `According to {{ codes.edition }}, The material should be taken as per {{ codes.clauses.material_prop` |
| 214 | T4 text rule | As per the clause 5.5.1.4 of {{ codes.edition }}, if there is an in-plane offset of a vertical seism | `clause {{ codes.clauses.in_plane_discontinuity }} of` |
| 215 | T4 text rule | If there is a discontinuity in a lateral force resisting path such as an out-of-plane of at least on | `clause {{ codes.clauses.out_of_plane_offset }} of {{ codes.edition }}` |
| 216 | T4 text rule | As per the clause {{ codes.clauses.soft_storey }}, a soft story is the one whose stiffness of the la | `{{ codes.clauses.soft_storey }} of {{ codes.edition }},` |
| 217 | T4 text rule | As per the clause {{ codes.clauses.soft_storey }} of {{ codes.edition }}, a soft story is the one wh | `in the story above,` |
| 218 | T4 text rule | As per the clause {{ codes.clauses.soft_storey }} of {{ codes.edition }}, a soft story is the one wh | `of the three storeys above.` |
| 219 | T4 text rule | No in-plane discontinuity is present in the structure. | `{{ analysis.in_plane_discontinuity_result }}` |
| 220 | T4 text rule | The building is rectangular in shape with no re-entrant corners. | `{{ analysis.reentrant_corner_result }}` |
| 221 | T4 text rule | No cut-outs larger to cause diaphragm discontinuity can be observed. | `{{ analysis.diaphragm_discontinuity_result }}` |
| 222 | T4 text rule | If there is a discontinuity in a lateral force resisting path such as an out-of-plane of at least on | `{{ analysis.out_of_plane_offset_result }}` |
| 223 | T4 text rule | As per Clause {{ codes.clauses.equivalent_static_method }} of {{ codes.edition }}, the Equivalent St | `{{ analysis.esm_applicability_statement }}` |
| 224 | T4 inserted paragraph | after 'Figure : Torsional Irregularity' | `{{ analysis.torsional_irregularity_result }}` |
| 225 | style override for analysis.in_plane_discontinuity_result | style: Heading4 | `style: BodyText` |
| 226 | style override for analysis.mass_irregularity_result | style: BodyText | `style: BodyText` |
