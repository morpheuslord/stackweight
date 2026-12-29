/** MOCK FIXTURE. The open values of scan 14, shaped like GET /scans/{id}/unknowns. */
import type { UnknownItem, UnknownsView } from "../api/types";
import { MOCK_SCAN_ID } from "./graph";

const base = { address: null, attribute: null, variable: null, fill: null, rescan_hint: null };

const other = (id: string, address: string, attribute: string, detail: string): UnknownItem => ({
  ...base,
  id,
  group: "other",
  address,
  attribute,
  readers: [],
  read_by: null,
  title: `${address}.${attribute}`,
  detail,
});

export const mockUnknowns: UnknownsView = {
  scan_id: MOCK_SCAN_ID,
  items: [
    {
      ...base,
      id: "u1",
      group: "variable",
      variable: "log_retention_days",
      readers: ["aws_cloudwatch_log_group.app"],
      read_by: "price",
      title: "var.log_retention_days",
      detail: "variable has no value: log_retention_days",
      fill: { label: "log_retention_days", unit: null, kind: "number" },
    },
    {
      ...base,
      id: "u2",
      group: "variable",
      variable: "api_max_size",
      readers: ["aws_instance.api[0]", "aws_instance.api[1]", "aws_instance.api[2]"],
      read_by: "capacity",
      title: "var.api_max_size",
      detail: "variable has no value: api_max_size",
      fill: { label: "api_max_size", unit: null, kind: "number" },
    },
    {
      ...base,
      id: "u3",
      group: "attribute",
      address: "aws_db_instance.main",
      attribute: "iops",
      readers: ["aws_db_instance.main"],
      read_by: "price",
      title: "aws_db_instance.main.iops",
      detail: "data source requires live lookup: aws_ssm_parameter",
    },
    other("u4", "aws_iam_role_policy.api", "policy", "variable has no value: client_name"),
    other("u5", "aws_instance.api[0]", "tags", "variable has no value: client_name"),
    {
      ...base,
      id: "u6",
      group: "other",
      variable: "client_name",
      readers: [],
      read_by: null,
      title: "var.client_name",
      detail: "variable has no value: client_name",
    },
    {
      ...base,
      id: "w1",
      group: "note",
      readers: [],
      read_by: null,
      title: "var file outside stack",
      detail: "../shared/prod.tfvars is outside the stack; not used",
      rescan_hint: "terragrunt.hcl:12",
    },
  ],
};
