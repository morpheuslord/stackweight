# Recorded pricing API responses

These files are hand-written in the formats the providers document for their pricing APIs.
They were not captured from live calls, and the prices in them are made up. Tests use them
through `respx`, so no test reaches the network.

- `aws/`: a Price List Bulk API region index and a per-region CSV offer file.
- `azure/`: two pages of the Retail Prices API, linked by `NextPageLink`.
- `gcp/`: a Cloud Billing Catalog service list and two SKU pages linked by `nextPageToken`.
