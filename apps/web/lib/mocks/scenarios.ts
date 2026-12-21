/** MOCK FIXTURE. Saved scenarios of scan 14. */
import type { Scenario } from "../api/types";
import { profileFor } from "../scenario/timeProfiles";
import { MOCK_SCAN_ID } from "./graph";

const base = {
  scan_id: MOCK_SCAN_ID,
  added_resources: [],
  unknown_fills: { attributes: {}, variables: {} },
  pricing_adjustments: null,
};

export const mockScenarios: Scenario[] = [
  {
    ...base,
    id: "scn_baseline",
    name: "Baseline",
    is_baseline: true,
    version: "1",
    overrides: {},
    toggles: {},
    load_inputs: {
      drivers: { users: 1000, messages_per_user: 1, images_per_user: 1 },
      peak_factor: 2,
      definition_set_version_id: "dsv_3",
      scale: 1,
      time_profile: profileFor("evening_peak"),
    },
  },
  {
    ...base,
    id: "scn_r6g",
    name: "db.r6g.large",
    is_baseline: false,
    version: "4",
    overrides: { "aws_db_instance.main": { instance_class: "db.r6g.large" } },
    toggles: {},
    load_inputs: {
      drivers: { users: 1000, messages_per_user: 1, images_per_user: 1 },
      peak_factor: 2,
      definition_set_version_id: "dsv_3",
      scale: 1,
      time_profile: profileFor("evening_peak"),
    },
  },
  {
    ...base,
    id: "scn_launch",
    name: "Launch week, 5,000 users",
    is_baseline: false,
    version: "2",
    overrides: { "aws_db_instance.main": { instance_class: "db.r6g.large" } },
    toggles: {},
    load_inputs: {
      drivers: { users: 5000, messages_per_user: 1, images_per_user: 1 },
      peak_factor: 3,
      definition_set_version_id: "dsv_3",
      scale: 1,
      time_profile: profileFor("evening_peak"),
    },
  },
];
