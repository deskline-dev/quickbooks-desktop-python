# Deskline QuickBooks Desktop API reference (Python)

Every operation in this library, grouped by path. Generated from the
QuickBooks Desktop subset of the Deskline OpenAPI document bundled in
this repository as `openapi.json`.

Coverage: 253 paths, 443 operations, 63 record types, 90 report types.

## `/health`

- `GET`: Service health

## `/v1/auth-sessions`

- `GET`: List auth sessions
- `POST`: Create a hosted connect auth session

## `/v1/auth-sessions/{id}`

- `GET`: Get an auth session

## `/v1/auth-sessions/{id}/regenerate`

- `POST`: Regenerate an auth session link

## `/v1/auth-sessions/{id}/revoke`

- `POST`: Revoke an auth session

## `/v1/connections`

- `GET`: List connections

## `/v1/connections/{id}`

- `GET`: Get a connection

## `/v1/connections/{id}/accounts`

- `GET`: List accounts
- `POST`: Create a account

## `/v1/connections/{id}/accounts/{recordId}`

- `GET`: Get one account
- `PATCH`: Update a account
- `DELETE`: Delete a account with safeguards

## `/v1/connections/{id}/api-keys`

- `GET`: List secret key metadata with restrictions, status, and rotation grace fields
- `POST`: Create a secret key, shown once, optionally restricted by resource, action, named record, and IP allowlist

## `/v1/connections/{id}/api-keys/{keyId}`

- `PATCH`: Rename a secret key or update its restrictions (restrictions need a session; a key cannot change its own)
- `DELETE`: Revoke a secret key

## `/v1/connections/{id}/api-keys/{keyId}/rotate`

- `POST`: Rotate a secret key with a grace period: replacement shown once, same scope and restrictions, old key refused after grace with KEY_ROTATION_GRACE_EXPIRED

## `/v1/connections/{id}/ar-refund-credit-cards`

- `GET`: List ar-refund-credit-cards
- `POST`: Create a ar-refund-credit-card

## `/v1/connections/{id}/ar-refund-credit-cards/{recordId}`

- `GET`: Get one ar-refund-credit-card
- `PATCH`: Update a ar-refund-credit-card
- `DELETE`: Delete a ar-refund-credit-card with safeguards

## `/v1/connections/{id}/ar-refund-credit-cards/{recordId}/void`

- `POST`: Void a ar-refund-credit-card

## `/v1/connections/{id}/attachments`

- `GET`: List Deskline-hosted attachments for one connection with recordType and recordId label filters and the published policy: 10 MiB per file, PDF PNG JPG CSV TXT allowlist with content sniffing, scanStatus not_scanned because no malware scanner is wired in, retention 30 days after disconnect. Not stored in QuickBooks
- `POST`: Upload one attachment as multipart form data with a file field, or JSON with fileName and contentBase64. Optional recordType plus recordId label and description. Needs read_write scope or a dashboard session

## `/v1/connections/{id}/attachments/{attachmentId}`

- `GET`: Get one attachment metadata record with sha256 and scanStatus; includeContentBase64=true adds the file bytes as base64
- `DELETE`: Delete one attachment with confirm true and delete access; stored bytes are deleted right away

## `/v1/connections/{id}/attachments/{attachmentId}/download`

- `GET`: Download the raw attachment file with content-disposition attachment, nosniff, x-scan-status, and x-content-sha256 headers. Audit-logged

## `/v1/connections/{id}/audit-log`

- `GET`: Connection audit log

## `/v1/connections/{id}/batch`

- `POST`: Batch: up to 25 ordered operations, per-operation results, no rollback

## `/v1/connections/{id}/bill-payment-credit-cards`

- `GET`: List bill-payment-credit-cards
- `POST`: Create a bill-payment-credit-card

## `/v1/connections/{id}/bill-payment-credit-cards/{recordId}`

- `GET`: Get one bill-payment-credit-card
- `PATCH`: Update a bill-payment-credit-card
- `DELETE`: Delete a bill-payment-credit-card with safeguards

## `/v1/connections/{id}/bill-payment-credit-cards/{recordId}/void`

- `POST`: Void a bill-payment-credit-card

## `/v1/connections/{id}/bill-payments`

- `GET`: List bill-payments
- `POST`: Create a bill-payment

## `/v1/connections/{id}/bill-payments/{recordId}`

- `GET`: Get one bill-payment
- `PATCH`: Update a bill-payment
- `DELETE`: Delete a bill-payment with safeguards

## `/v1/connections/{id}/bill-payments/{recordId}/void`

- `POST`: Void a bill-payment

## `/v1/connections/{id}/billing-rates`

- `GET`: List billing-rates
- `POST`: Create a billing-rate

## `/v1/connections/{id}/billing-rates/{recordId}`

- `GET`: Get one billing-rate
- `PATCH`: Update a billing-rate
- `DELETE`: Delete a billing-rate with safeguards

## `/v1/connections/{id}/bills`

- `GET`: List bills
- `POST`: Create a bill

## `/v1/connections/{id}/bills-to-pay`

- `GET`: Unpaid bills derived from the bills list, earliest due date first, with amountDue and totalAmountDue; vendorId, dueAfter, and dueBefore filters

## `/v1/connections/{id}/bills/{recordId}`

- `GET`: Get one bill
- `PATCH`: Update a bill
- `DELETE`: Delete a bill with safeguards

## `/v1/connections/{id}/bills/{recordId}/void`

- `POST`: Void a bill

## `/v1/connections/{id}/build-assemblies`

- `GET`: List build-assemblies
- `POST`: Create a build-assembly (add-only in qbXML, no update)

## `/v1/connections/{id}/build-assemblies/{recordId}`

- `GET`: Get one build-assembly
- `DELETE`: Delete a build-assembly with safeguards

## `/v1/connections/{id}/change-feed/disable`

- `POST`: Disable change feed capture

## `/v1/connections/{id}/change-feed/enable`

- `POST`: Enable change feed capture

## `/v1/connections/{id}/change-feed/settings`

- `GET`: Get change feed opt-in settings
- `PATCH`: Enable or disable change feed capture
- `PUT`: Enable or disable change feed capture (PUT alias)

## `/v1/connections/{id}/changes`

- `GET`: List change feed entries, 90-day retention

## `/v1/connections/{id}/charges`

- `GET`: List charges
- `POST`: Create a charge

## `/v1/connections/{id}/charges/{recordId}`

- `GET`: Get one charge
- `PATCH`: Update a charge
- `DELETE`: Delete a charge with safeguards

## `/v1/connections/{id}/charges/{recordId}/void`

- `POST`: Void a charge

## `/v1/connections/{id}/checks`

- `GET`: List checks
- `POST`: Create a check

## `/v1/connections/{id}/checks/{recordId}`

- `GET`: Get one check
- `PATCH`: Update a check
- `DELETE`: Delete a check with safeguards

## `/v1/connections/{id}/checks/{recordId}/void`

- `POST`: Void a check

## `/v1/connections/{id}/classes`

- `GET`: List classes
- `POST`: Create a class

## `/v1/connections/{id}/classes/{recordId}`

- `GET`: Get one class
- `PATCH`: Update a class
- `DELETE`: Delete a class with safeguards

## `/v1/connections/{id}/closing-date`

- `GET`: Get the connection closing date and its source (configured, observed, sample, or none)
- `PATCH`: Set or clear the configured closing date; writes dated on or before it are refused unless overridden with a reason
- `PUT`: Set or clear the configured closing date (PUT alias)

## `/v1/connections/{id}/company`

- `GET`: List company

## `/v1/connections/{id}/company-file`

- `GET`: Get the multi-file host mode and recorded company file path
- `PATCH`: Set or clear the absolute Windows .qbw path returned to Web Connector so it can open this file from the no-company-open screen
- `PUT`: Set or clear the company file path (PUT alias)

## `/v1/connections/{id}/company/{recordId}`

- `GET`: Get one company

## `/v1/connections/{id}/conversion-preview`

- `GET`: Preview production conversion pricing

## `/v1/connections/{id}/convert-to-production`

- `POST`: Convert a connection to production

## `/v1/connections/{id}/credit-card-charges`

- `GET`: List credit-card-charges
- `POST`: Create a credit-card-charge

## `/v1/connections/{id}/credit-card-charges/{recordId}`

- `GET`: Get one credit-card-charge
- `PATCH`: Update a credit-card-charge
- `DELETE`: Delete a credit-card-charge with safeguards

## `/v1/connections/{id}/credit-card-charges/{recordId}/void`

- `POST`: Void a credit-card-charge

## `/v1/connections/{id}/credit-card-credits`

- `GET`: List credit-card-credits
- `POST`: Create a credit-card-credit

## `/v1/connections/{id}/credit-card-credits/{recordId}`

- `GET`: Get one credit-card-credit
- `PATCH`: Update a credit-card-credit
- `DELETE`: Delete a credit-card-credit with safeguards

## `/v1/connections/{id}/credit-card-credits/{recordId}/void`

- `POST`: Void a credit-card-credit

## `/v1/connections/{id}/credit-memos`

- `GET`: List credit-memos
- `POST`: Create a credit-memo

## `/v1/connections/{id}/credit-memos/{recordId}`

- `GET`: Get one credit-memo
- `PATCH`: Update a credit-memo
- `DELETE`: Delete a credit-memo with safeguards

## `/v1/connections/{id}/credit-memos/{recordId}/void`

- `POST`: Void a credit-memo

## `/v1/connections/{id}/currencies`

- `GET`: List currencies
- `POST`: Create a currency

## `/v1/connections/{id}/currencies/{recordId}`

- `GET`: Get one currency
- `PATCH`: Update a currency
- `DELETE`: Delete a currency with safeguards

## `/v1/connections/{id}/custom-field-definitions`

- `GET`: List custom field definitions, record and line scope, with recordType and scope filters
- `POST`: Create a custom field definition (name, type, recordTypes, scope record or line); schema version increments

## `/v1/connections/{id}/custom-field-definitions/{definitionId}`

- `GET`: Get one custom field definition
- `PATCH`: Update or rename a definition; renames migrate stored values
- `PUT`: Update a definition (PUT alias)
- `DELETE`: Delete a definition with confirm true; stored values are preserved

## `/v1/connections/{id}/customer-messages`

- `GET`: List customer-messages
- `POST`: Create a customer-message

## `/v1/connections/{id}/customer-messages/{recordId}`

- `GET`: Get one customer-message
- `PATCH`: Update a customer-message
- `DELETE`: Delete a customer-message with safeguards

## `/v1/connections/{id}/customer-types`

- `GET`: List customer-types
- `POST`: Create a customer-type

## `/v1/connections/{id}/customer-types/{recordId}`

- `GET`: Get one customer-type
- `PATCH`: Update a customer-type
- `DELETE`: Delete a customer-type with safeguards

## `/v1/connections/{id}/customers`

- `GET`: List customers
- `POST`: Create a customer

## `/v1/connections/{id}/customers/{recordId}`

- `GET`: Get one customer
- `PATCH`: Update a customer
- `DELETE`: Delete a customer with safeguards

## `/v1/connections/{id}/dashboard/accounts`

- `GET`: List accounts with a dashboard session

## `/v1/connections/{id}/dashboard/bill-payments`

- `GET`: List bill-payments with a dashboard session

## `/v1/connections/{id}/dashboard/bills`

- `GET`: List bills with a dashboard session

## `/v1/connections/{id}/dashboard/checks`

- `GET`: List checks with a dashboard session

## `/v1/connections/{id}/dashboard/classes`

- `GET`: List classes with a dashboard session

## `/v1/connections/{id}/dashboard/credit-memos`

- `GET`: List credit-memos with a dashboard session

## `/v1/connections/{id}/dashboard/currencies`

- `GET`: List currencies with a dashboard session

## `/v1/connections/{id}/dashboard/customer-messages`

- `GET`: List customer-messages with a dashboard session

## `/v1/connections/{id}/dashboard/customer-types`

- `GET`: List customer-types with a dashboard session

## `/v1/connections/{id}/dashboard/customers`

- `GET`: List customers with a dashboard session
- `POST`: Create a customer with a dashboard session

## `/v1/connections/{id}/dashboard/customers/{recordId}`

- `PATCH`: Update a customer with a dashboard session

## `/v1/connections/{id}/dashboard/date-driven-terms`

- `GET`: List date-driven-terms with a dashboard session

## `/v1/connections/{id}/dashboard/deposits`

- `GET`: List deposits with a dashboard session

## `/v1/connections/{id}/dashboard/employees`

- `GET`: List employees with a dashboard session

## `/v1/connections/{id}/dashboard/estimates`

- `GET`: List estimates with a dashboard session

## `/v1/connections/{id}/dashboard/invoices`

- `GET`: List invoices with a dashboard session

## `/v1/connections/{id}/dashboard/item-receipts`

- `GET`: List item-receipts with a dashboard session

## `/v1/connections/{id}/dashboard/items`

- `GET`: List items with a dashboard session

## `/v1/connections/{id}/dashboard/job-types`

- `GET`: List job-types with a dashboard session

## `/v1/connections/{id}/dashboard/journal-entries`

- `GET`: List journal-entries with a dashboard session

## `/v1/connections/{id}/dashboard/other-names`

- `GET`: List other-names with a dashboard session

## `/v1/connections/{id}/dashboard/payment-methods`

- `GET`: List payment-methods with a dashboard session

## `/v1/connections/{id}/dashboard/payments`

- `GET`: List payments with a dashboard session

## `/v1/connections/{id}/dashboard/price-levels`

- `GET`: List price-levels with a dashboard session

## `/v1/connections/{id}/dashboard/purchase-orders`

- `GET`: List purchase-orders with a dashboard session

## `/v1/connections/{id}/dashboard/sales-orders`

- `GET`: List sales-orders with a dashboard session

## `/v1/connections/{id}/dashboard/sales-receipts`

- `GET`: List sales-receipts with a dashboard session

## `/v1/connections/{id}/dashboard/sales-reps`

- `GET`: List sales-reps with a dashboard session

## `/v1/connections/{id}/dashboard/sales-tax-codes`

- `GET`: List sales-tax-codes with a dashboard session

## `/v1/connections/{id}/dashboard/ship-methods`

- `GET`: List ship-methods with a dashboard session

## `/v1/connections/{id}/dashboard/terms`

- `GET`: List terms with a dashboard session

## `/v1/connections/{id}/dashboard/transfers`

- `GET`: List transfers with a dashboard session

## `/v1/connections/{id}/dashboard/vehicles`

- `GET`: List vehicles with a dashboard session

## `/v1/connections/{id}/dashboard/vendor-credits`

- `GET`: List vendor-credits with a dashboard session

## `/v1/connections/{id}/dashboard/vendor-types`

- `GET`: List vendor-types with a dashboard session

## `/v1/connections/{id}/dashboard/vendors`

- `GET`: List vendors with a dashboard session

## `/v1/connections/{id}/date-driven-terms`

- `GET`: List date-driven-terms
- `POST`: Create a date-driven-terms

## `/v1/connections/{id}/date-driven-terms/{recordId}`

- `GET`: Get one date-driven-terms
- `PATCH`: Update a date-driven-terms
- `DELETE`: Delete a date-driven-terms with safeguards

## `/v1/connections/{id}/deleted-list-objects`

- `GET`: Deleted list object IDs from the change feed, newest first; recordType, deletedAfter, and deletedBefore filters. Capture is opt-in and retention is 90 days

## `/v1/connections/{id}/deleted-lists`

- `GET`: List deleted-lists

## `/v1/connections/{id}/deleted-lists/{recordId}`

- `GET`: Get one deleted-list

## `/v1/connections/{id}/deleted-transactions`

- `GET`: List deleted-transactions

## `/v1/connections/{id}/deleted-transactions/{recordId}`

- `GET`: Get one deleted-transaction

## `/v1/connections/{id}/deposits`

- `GET`: List deposits
- `POST`: Create a deposit

## `/v1/connections/{id}/deposits/{recordId}`

- `GET`: Get one deposit
- `PATCH`: Update a deposit
- `DELETE`: Delete a deposit with safeguards

## `/v1/connections/{id}/deposits/{recordId}/void`

- `POST`: Void a deposit

## `/v1/connections/{id}/disconnect`

- `POST`: Disconnect a connection

## `/v1/connections/{id}/employees`

- `GET`: List employees
- `POST`: Create a employee

## `/v1/connections/{id}/employees/{recordId}`

- `GET`: Get one employee
- `PATCH`: Update a employee
- `DELETE`: Delete a employee with safeguards

## `/v1/connections/{id}/estimates`

- `GET`: List estimates
- `POST`: Create a estimate

## `/v1/connections/{id}/estimates/{recordId}`

- `GET`: Get one estimate
- `PATCH`: Update a estimate
- `DELETE`: Delete a estimate with safeguards

## `/v1/connections/{id}/health-timeline`

- `GET`: Connection health timeline

## `/v1/connections/{id}/host`

- `GET`: List host

## `/v1/connections/{id}/host/{recordId}`

- `GET`: Get one host

## `/v1/connections/{id}/inventory-adjustments`

- `GET`: List inventory-adjustments
- `POST`: Create a inventory-adjustment (add-only in qbXML, no update)

## `/v1/connections/{id}/inventory-adjustments/{recordId}`

- `GET`: Get one inventory-adjustment
- `DELETE`: Delete a inventory-adjustment with safeguards

## `/v1/connections/{id}/inventory-site-locations`

- `GET`: List inventory-site-locations
- `POST`: Create a inventory-site-location

## `/v1/connections/{id}/inventory-site-locations/{recordId}`

- `GET`: Get one inventory-site-location
- `PATCH`: Update a inventory-site-location
- `DELETE`: Delete a inventory-site-location with safeguards

## `/v1/connections/{id}/inventory-sites`

- `GET`: List inventory-sites
- `POST`: Create a inventory-site

## `/v1/connections/{id}/inventory-sites/{recordId}`

- `GET`: Get one inventory-site
- `PATCH`: Update a inventory-site
- `DELETE`: Delete a inventory-site with safeguards

## `/v1/connections/{id}/inventory-transfers`

- `GET`: List inventory-transfers
- `POST`: Create a inventory-transfer (add-only in qbXML, no update)

## `/v1/connections/{id}/inventory-transfers/{recordId}`

- `GET`: Get one inventory-transfer
- `DELETE`: Delete a inventory-transfer with safeguards

## `/v1/connections/{id}/inventory/adjustments`

- `GET`: List inventory adjustments with itemId and siteId filters; real connections read InventoryAdjustmentQuery
- `POST`: Create an inventory adjustment: accountId, lines with quantity or value change and serial or lot; sample moves labelled sample quantity, real queues InventoryAdjustmentAdd

## `/v1/connections/{id}/inventory/assemblies`

- `GET`: List inventory assemblies: items with component lines and buildable quantity

## `/v1/connections/{id}/inventory/assemblies/{assemblyId}`

- `GET`: Get one inventory assembly with components and buildable quantity

## `/v1/connections/{id}/inventory/builds`

- `GET`: List inventory builds; real connections read BuildAssemblyQuery
- `POST`: Build an inventory assembly with optional site and serial or lot header; sample consumes labelled sample components, real queues BuildAssemblyAdd

## `/v1/connections/{id}/inventory/quantities`

- `GET`: List inventory quantities per stocked item with itemId and siteId filters; oversized reads refused whole

## `/v1/connections/{id}/inventory/serial-lots`

- `GET`: List serial and lot rows derived from adjustment, transfer, and build lines; no standalone qbXML query exists and no row is invented

## `/v1/connections/{id}/inventory/sites`

- `GET`: List inventory sites known for the connection; empty with siteDetailKnown false where no site detail is modelled, refresh=quickbooks reads InventorySiteQuery and ItemSitesQuery

## `/v1/connections/{id}/inventory/transfers`

- `GET`: List inventory transfers between sites; real connections read TransferInventoryQuery
- `POST`: Transfer inventory between sites with serial or lot lines; sample moves labelled sample site quantity, real queues TransferInventoryAdd

## `/v1/connections/{id}/invoices`

- `GET`: List invoices
- `POST`: Create a invoice

## `/v1/connections/{id}/invoices/{recordId}`

- `GET`: Get one invoice
- `PATCH`: Update a invoice
- `DELETE`: Delete a invoice with safeguards

## `/v1/connections/{id}/invoices/{recordId}/void`

- `POST`: Void a invoice

## `/v1/connections/{id}/item-receipts`

- `GET`: List item-receipts
- `POST`: Create a item-receipt

## `/v1/connections/{id}/item-receipts/{recordId}`

- `GET`: Get one item-receipt
- `PATCH`: Update a item-receipt
- `DELETE`: Delete a item-receipt with safeguards

## `/v1/connections/{id}/item-receipts/{recordId}/void`

- `POST`: Void a item-receipt

## `/v1/connections/{id}/item-sites`

- `GET`: List item-sites

## `/v1/connections/{id}/item-sites/{recordId}`

- `GET`: Get one item-site

## `/v1/connections/{id}/items`

- `GET`: List items
- `POST`: Create a item

## `/v1/connections/{id}/items/{recordId}`

- `GET`: Get one item
- `PATCH`: Update a item
- `DELETE`: Delete a item with safeguards

## `/v1/connections/{id}/job-types`

- `GET`: List job-types
- `POST`: Create a job-type

## `/v1/connections/{id}/job-types/{recordId}`

- `GET`: Get one job-type
- `PATCH`: Update a job-type
- `DELETE`: Delete a job-type with safeguards

## `/v1/connections/{id}/journal-entries`

- `GET`: List journal-entries
- `POST`: Create a journal-entry

## `/v1/connections/{id}/journal-entries/{recordId}`

- `GET`: Get one journal-entry
- `PATCH`: Update a journal-entry
- `DELETE`: Delete a journal-entry with safeguards

## `/v1/connections/{id}/journal-entries/{recordId}/void`

- `POST`: Void a journal-entry

## `/v1/connections/{id}/liability-adjustments`

- `GET`: List liability-adjustments
- `POST`: Create a liability-adjustment (add-only in qbXML, no update)

## `/v1/connections/{id}/liability-adjustments/{recordId}`

- `GET`: Get one liability-adjustment
- `DELETE`: Delete a liability-adjustment with safeguards

## `/v1/connections/{id}/other-names`

- `GET`: List other-names
- `POST`: Create a other-name

## `/v1/connections/{id}/other-names/{recordId}`

- `GET`: Get one other-name
- `PATCH`: Update a other-name
- `DELETE`: Delete a other-name with safeguards

## `/v1/connections/{id}/payment-methods`

- `GET`: List payment-methods
- `POST`: Create a payment-method

## `/v1/connections/{id}/payment-methods/{recordId}`

- `GET`: Get one payment-method
- `PATCH`: Update a payment-method
- `DELETE`: Delete a payment-method with safeguards

## `/v1/connections/{id}/payments`

- `GET`: List payments
- `POST`: Create a payment

## `/v1/connections/{id}/payments-to-deposit`

- `GET`: Undeposited payments derived from the payments and deposits lists, with undepositedAmount and totalUndepositedAmount; customerId, from, and to filters. The deposit match is a labelled derivation

## `/v1/connections/{id}/payments/{recordId}`

- `GET`: Get one payment
- `PATCH`: Update a payment
- `DELETE`: Delete a payment with safeguards

## `/v1/connections/{id}/payments/{recordId}/void`

- `POST`: Void a payment

## `/v1/connections/{id}/payroll-non-wage-items`

- `GET`: List payroll-non-wage-items
- `POST`: Create a payroll-non-wage-item

## `/v1/connections/{id}/payroll-non-wage-items/{recordId}`

- `GET`: Get one payroll-non-wage-item
- `PATCH`: Update a payroll-non-wage-item
- `DELETE`: Delete a payroll-non-wage-item with safeguards

## `/v1/connections/{id}/payroll-wage-items`

- `GET`: List payroll-wage-items
- `POST`: Create a payroll-wage-item

## `/v1/connections/{id}/payroll-wage-items/{recordId}`

- `GET`: Get one payroll-wage-item
- `PATCH`: Update a payroll-wage-item
- `DELETE`: Delete a payroll-wage-item with safeguards

## `/v1/connections/{id}/preferences`

- `GET`: List preferences

## `/v1/connections/{id}/preferences/{recordId}`

- `GET`: Get one preferences

## `/v1/connections/{id}/preview`

- `POST`: Dry-run a modelled write: diff, effects, duplicate and closing-date checks, structured refusals, changes nothing

## `/v1/connections/{id}/price-levels`

- `GET`: List price-levels
- `POST`: Create a price-level

## `/v1/connections/{id}/price-levels/{recordId}`

- `GET`: Get one price-level
- `PATCH`: Update a price-level
- `DELETE`: Delete a price-level with safeguards

## `/v1/connections/{id}/purchase-orders`

- `GET`: List purchase-orders
- `POST`: Create a purchase-order

## `/v1/connections/{id}/purchase-orders/{recordId}`

- `GET`: Get one purchase-order
- `PATCH`: Update a purchase-order
- `DELETE`: Delete a purchase-order with safeguards

## `/v1/connections/{id}/qwc`

- `GET`: Download a fresh .qwc file for an existing connection (session only)

## `/v1/connections/{id}/raw-qbxml`

- `POST`: Raw qbXML passthrough in XML or JSON, scoped and audit-logged

## `/v1/connections/{id}/reports`

- `GET`: List the ninety reports with category, date controls, basis options, export formats, and limits

## `/v1/connections/{id}/reports/{reportType}`

- `GET`: Run one of the ninety reports as JSON, or format=csv for the same rows as CSV text

## `/v1/connections/{id}/requests`

- `GET`: Connection request log

## `/v1/connections/{id}/reset-file`

- `POST`: Reset a moved company file

## `/v1/connections/{id}/sales-orders`

- `GET`: List sales-orders
- `POST`: Create a sales-order

## `/v1/connections/{id}/sales-orders/{recordId}`

- `GET`: Get one sales-order
- `PATCH`: Update a sales-order
- `DELETE`: Delete a sales-order with safeguards

## `/v1/connections/{id}/sales-receipts`

- `GET`: List sales-receipts
- `POST`: Create a sales-receipt

## `/v1/connections/{id}/sales-receipts/{recordId}`

- `GET`: Get one sales-receipt
- `PATCH`: Update a sales-receipt
- `DELETE`: Delete a sales-receipt with safeguards

## `/v1/connections/{id}/sales-receipts/{recordId}/void`

- `POST`: Void a sales-receipt

## `/v1/connections/{id}/sales-reps`

- `GET`: List sales-reps
- `POST`: Create a sales-rep

## `/v1/connections/{id}/sales-reps/{recordId}`

- `GET`: Get one sales-rep
- `PATCH`: Update a sales-rep
- `DELETE`: Delete a sales-rep with safeguards

## `/v1/connections/{id}/sales-tax-codes`

- `GET`: List sales-tax-codes
- `POST`: Create a sales-tax-code

## `/v1/connections/{id}/sales-tax-codes/{recordId}`

- `GET`: Get one sales-tax-code
- `PATCH`: Update a sales-tax-code
- `DELETE`: Delete a sales-tax-code with safeguards

## `/v1/connections/{id}/sales-tax-payment-checks`

- `GET`: List sales-tax-payment-checks
- `POST`: Create a sales-tax-payment-check

## `/v1/connections/{id}/sales-tax-payment-checks/{recordId}`

- `GET`: Get one sales-tax-payment-check
- `PATCH`: Update a sales-tax-payment-check
- `DELETE`: Delete a sales-tax-payment-check with safeguards

## `/v1/connections/{id}/sales-tax-payment-checks/{recordId}/void`

- `POST`: Void a sales-tax-payment-check

## `/v1/connections/{id}/schema`

- `GET`: Discovered schema and custom fields

## `/v1/connections/{id}/ship-methods`

- `GET`: List ship-methods
- `POST`: Create a ship-method

## `/v1/connections/{id}/ship-methods/{recordId}`

- `GET`: Get one ship-method
- `PATCH`: Update a ship-method
- `DELETE`: Delete a ship-method with safeguards

## `/v1/connections/{id}/special-accounts`

- `GET`: List special-accounts

## `/v1/connections/{id}/special-accounts/{recordId}`

- `GET`: Get one special-account

## `/v1/connections/{id}/status`

- `GET`: Connection health: readiness, cause and guide, last check-in, next expected poll, sync schedule, queue age, file identity, verification

## `/v1/connections/{id}/sync-schedule`

- `GET`: Get the expected check-in interval and next expected poll
- `PATCH`: Set the expected check-in interval in seconds or minutes (host-side schedule expectation)
- `PUT`: Set the expected check-in interval in seconds or minutes (PUT alias)

## `/v1/connections/{id}/terms`

- `GET`: List terms
- `POST`: Create a terms

## `/v1/connections/{id}/terms/{recordId}`

- `GET`: Get one terms
- `PATCH`: Update a terms
- `DELETE`: Delete a terms with safeguards

## `/v1/connections/{id}/test`

- `POST`: Run a connection test query

## `/v1/connections/{id}/time-trackings`

- `GET`: List time-trackings
- `POST`: Create a time-tracking

## `/v1/connections/{id}/time-trackings/{recordId}`

- `GET`: Get one time-tracking
- `PATCH`: Update a time-tracking
- `DELETE`: Delete a time-tracking with safeguards

## `/v1/connections/{id}/to-dos`

- `GET`: List to-dos
- `POST`: Create a to-do

## `/v1/connections/{id}/to-dos/{recordId}`

- `GET`: Get one to-do
- `PATCH`: Update a to-do
- `DELETE`: Delete a to-do with safeguards

## `/v1/connections/{id}/transactions`

- `GET`: Transactions across the fifteen transaction record types, newest txnDate first, each row labelled recordType; type, from, and to filters

## `/v1/connections/{id}/transactions/{recordId}`

- `GET`: Get one transaction by ID, searching transaction types unless type names one

## `/v1/connections/{id}/transactions/{type}/{recordId}`

- `GET`: Get one transaction by type and ID

## `/v1/connections/{id}/transfers`

- `GET`: List transfers
- `POST`: Create a transfer

## `/v1/connections/{id}/transfers/{recordId}`

- `GET`: Get one transfer
- `PATCH`: Update a transfer
- `DELETE`: Delete a transfer with safeguards

## `/v1/connections/{id}/transfers/{recordId}/void`

- `POST`: Void a transfer

## `/v1/connections/{id}/unit-of-measure-sets`

- `GET`: List unit-of-measure-sets
- `POST`: Create a unit-of-measure-set

## `/v1/connections/{id}/unit-of-measure-sets/{recordId}`

- `GET`: Get one unit-of-measure-set
- `PATCH`: Update a unit-of-measure-set
- `DELETE`: Delete a unit-of-measure-set with safeguards

## `/v1/connections/{id}/vehicle-mileages`

- `GET`: List vehicle-mileages
- `POST`: Create a vehicle-mileage

## `/v1/connections/{id}/vehicle-mileages/{recordId}`

- `GET`: Get one vehicle-mileage
- `PATCH`: Update a vehicle-mileage
- `DELETE`: Delete a vehicle-mileage with safeguards

## `/v1/connections/{id}/vehicles`

- `GET`: List vehicles
- `POST`: Create a vehicle

## `/v1/connections/{id}/vehicles/{recordId}`

- `GET`: Get one vehicle
- `PATCH`: Update a vehicle
- `DELETE`: Delete a vehicle with safeguards

## `/v1/connections/{id}/vendor-credits`

- `GET`: List vendor-credits
- `POST`: Create a vendor-credit

## `/v1/connections/{id}/vendor-credits/{recordId}`

- `GET`: Get one vendor-credit
- `PATCH`: Update a vendor-credit
- `DELETE`: Delete a vendor-credit with safeguards

## `/v1/connections/{id}/vendor-credits/{recordId}/void`

- `POST`: Void a vendor-credit

## `/v1/connections/{id}/vendor-types`

- `GET`: List vendor-types
- `POST`: Create a vendor-type

## `/v1/connections/{id}/vendor-types/{recordId}`

- `GET`: Get one vendor-type
- `PATCH`: Update a vendor-type
- `DELETE`: Delete a vendor-type with safeguards

## `/v1/connections/{id}/vendors`

- `GET`: List vendors
- `POST`: Create a vendor

## `/v1/connections/{id}/vendors/{recordId}`

- `GET`: Get one vendor
- `PATCH`: Update a vendor
- `DELETE`: Delete a vendor with safeguards

## `/v1/connections/{id}/workers-comp-codes`

- `GET`: List workers-comp-codes
- `POST`: Create a workers-comp-code

## `/v1/connections/{id}/workers-comp-codes/{recordId}`

- `GET`: Get one workers-comp-code
- `PATCH`: Update a workers-comp-code
- `DELETE`: Delete a workers-comp-code with safeguards

## `/v1/connections/{id}/ytd-adjustments`

- `GET`: List ytd-adjustments
- `POST`: Create a ytd-adjustment (add-only in qbXML, no update)

## `/v1/connections/{id}/ytd-adjustments/{recordId}`

- `GET`: Get one ytd-adjustment
- `DELETE`: Delete a ytd-adjustment with safeguards

## `/v1/connections/{id}/{recordType}/{recordId}/set-custom-fields`

- `POST`: Set record-scope custom fields on one record: only the supplied fields change, other custom fields and raw data are preserved, editSequence optional with stale values refused

## `/v1/end-users`

- `GET`: List end users
- `POST`: Create an end user

## `/v1/end-users/{id}`

- `GET`: Get an end user
- `PATCH`: Update an end user
- `DELETE`: Delete an end user with safeguards

## `/v1/end-users/{id}/transfer`

- `POST`: Transfer an end user between projects

## `/v1/sample/export`

- `GET`: Export sample records as JSON

## `/v1/sample/faults`

- `GET`: List sandbox fault scenarios and the active fault, sample only

## `/v1/sample/faults/clear`

- `POST`: Clear the active sandbox fault, keeping sample records

## `/v1/sample/faults/{id}/activate`

- `POST`: Activate one sandbox fault on the sample connection

## `/v1/sample/playground`

- `GET`: Playground operations, faults, and sample status

## `/v1/sample/playground/run`

- `POST`: Run one allowlisted playground operation, sample only

## `/v1/sample/reset`

- `POST`: Reset sample records to the seeded set

## `/v1/sample/seed`

- `POST`: Seed the sample company, idempotent

## `/v1/webhook-deliveries`

- `GET`: Webhook delivery log with search and filters

## `/v1/webhook-deliveries/{id}/replay`

- `POST`: Replay one webhook delivery: same event ID, replay marker, new delivery row

## `/v1/webhook-deliveries/{id}/retry`

- `POST`: Retry one pending or failed webhook delivery now

## `/v1/webhook-endpoints`

- `GET`: List webhook endpoints
- `POST`: Create a webhook endpoint, signing secret shown once

## `/v1/webhook-endpoints/{id}`

- `GET`: Get a webhook endpoint
- `PATCH`: Update a webhook endpoint
- `DELETE`: Delete a webhook endpoint

## `/v1/webhook-endpoints/{id}/deliveries`

- `GET`: Delivery log for one endpoint

## `/v1/webhook-endpoints/{id}/rotate-secret`

- `POST`: Rotate the signing secret, shown once

## `/v1/webhook-endpoints/{id}/test`

- `POST`: Send a signed webhook test event

## `/v1/webhook-events`

- `GET`: List emitted webhook events with search and filters
