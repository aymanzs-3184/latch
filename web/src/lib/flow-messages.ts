export const flowMessages = {
  demo: 'Demo mode · use test files only · no server upload', home: 'Latch home',
  title: 'Start with your lease.', intro: 'Upload a PDF, Word file or photos of your Victorian rental agreement. We will ask you to confirm anything we cannot read with confidence.',
  upload: 'Your rental agreement', choose: 'Choose a PDF, Word file or photos', camera: 'Take photos', formats: 'One PDF or Word (.docx) file, or JPG/PNG/HEIC photos. Up to 15 MB after preparation.',
  selected: 'Selected files', start: 'Check my lease', preparing: 'Preparing your file…', uploading: 'Uploading…', checking: 'Starting the check…', cancel: 'Cancel',
  privacy: 'Your lease can contain personal information. Names, contact details and addresses are removed before a model reads the lease, and the model provider may process the redacted pages outside Australia. You can delete this case from the report. This tool checks a limited set of rules.',
  scenario: 'Demo path', happy: 'Report directly', needs_input: 'Ask me to confirm fields', unreadable_document: 'Unreadable document', not_a_lease: 'Wrong document', internal: 'Processing error',
  progressTitle: 'Taking a closer look', progressIntro: 'You can keep this page open. Checking pauses in the browser when the tab is hidden.',
  queued: 'Waiting to start', render: 'Reading your pages', redact: 'Protecting personal details', extract: 'Reading the numbers and dates', gate: 'Checking what needs confirmation', classify: 'Looking at the clauses', rules: 'Checking the numbers', report: 'Putting your report together', done: 'Your report is ready',
  retrying: 'Connection interrupted. We will try again.', retry: 'Try again', newCheck: 'Start a new check',
  reviewTitle: 'A quick check from you', reviewIntro: 'Please check each value against your agreement. A proposed value is not confirmed until you edit it or tick the box.',
  bond_amount: 'Bond amount (AUD)', rent_amount: 'Rent amount (AUD)', rent_period: 'Rent period', agreement_date: 'Date the agreement was made', start_date: 'Tenancy start date', end_date: 'Tenancy end date',
  other_security_amount: 'Other deposits on top of the bond (AUD, total)', advance_rent_amount: 'Rent to pay in advance (AUD)', advance_rent_period: 'Rent to pay in advance (period)',
  bond_paid_date: 'Date the bond was paid', bond_lodged_date: 'Date the bond was lodged with the RTBA', bond_lodgement: 'Where the agreement says the bond goes',
  notice_date: 'Date of the rent increase notice', increase_effective_date: 'Date the rent increase starts',
  increase_interval: 'How often the agreement lets rent go up', increase_notice: 'Notice of a rent increase the agreement promises',
  lodged: 'Lodged with the RTBA', not_lodged: 'Not lodged with the RTBA (kept by someone else)', durationHint: 'For example: 6 months, 30 days',
  unconfirmed: 'Not confirmed', confirmed: 'Confirmed', confirm: 'This is correct', unknown: "I can't find this value", required: 'The agreement date must be confirmed to choose the applicable rules.',
  checkPage: 'Check this area on your redacted page.', showPage: 'Show the full redacted page', noCrop: 'We could not locate the value on the page. Please check the agreement.', pageImageError: 'The page image is unavailable. Please check your agreement.',
  continue: 'Confirm and continue', save: 'Sending your confirmations…', allConfirmed: 'Confirm every proposed field, or choose that you cannot find it.',
  week: 'Per week', fortnight: 'Per fortnight', calendar_month: 'Per calendar month',
  loading: 'Loading…', reportTitle: 'Your report', demoReport: 'Sample report only. The demo does not assess the uploaded file or your answers.',
  download: 'Download PDF to send to your agent', downloading: 'Preparing PDF…', downloadNote: 'The PDF is made on this device and lists every item with its suggested next step.',
  delete: 'Delete my data',deleteTitle: 'Delete this case?', deleteText: 'This removes the uploaded document and its results. You will need to start again to get another report.', deleteConfirm: 'Delete this case', keep: 'Keep this case', deleting: 'Deleting…', deleted: 'This case has been deleted.',
  errorTitle: 'We could not finish that step',
  noFiles: 'No files selected', noPhotos: 'No photos selected', fileOne: '1 file selected', photoOne: '1 photo selected', fileMany: '{count} files selected', photoMany: '{count} photos selected',
} as const;

export const errors = {
  demo_worker_active: 'Reload this page before using the live service.',
  unreadable_document: 'We could not read this file. Retake clear photos of all pages, with even lighting and no cut-off text.',
  not_a_lease: 'This does not look like a rental agreement. Please choose your lease document.',
  internal: 'Something went wrong. Try again, or start a new check.',
  not_found: 'This case is unavailable or has been deleted. Start a new check.',
  invalid_value: 'A value could not be read. Check the amount or calendar date.',
  invalid_money: 'Enter a non-negative AUD amount, such as 620.00.', invalid_date: 'Enter a valid date in DD/MM/YYYY.',
  invalid_period: 'Choose one of the options.', invalid_duration: 'Enter a number and a unit, such as 6 months or 30 days.', upload_failed: 'The upload did not finish. Check your connection and try again.',
  upload_missing: 'The upload did not finish. Try the upload again.', upload_mismatch: 'The uploaded file size does not match. Choose the file again.',
  too_large: 'The prepared file is larger than 15 MB. Use a smaller PDF or fewer photos.', empty_file: 'The selected file is empty.',
  unsupported_file: 'Choose one PDF or Word (.docx) file, or JPG/PNG/HEIC photos. Documents and photos cannot be mixed.',
  image_decode: 'This photo cannot be opened here. Convert HEIC to JPG/PNG or choose a PDF.',
  bond_lodged_date_unsupported: 'Receipt-date checking is not available yet. Leave that date blank.',
  rate_limited: 'Too many checks. Please wait before trying again.', already_processed: 'This document was already checked. Start a new check.',
  over_budget: 'Latch has reached its limit of checks for today. Please try again tomorrow.',
  no_case: 'Your session has ended or cookies are blocked. Allow cookies for this site, then start a new check.',
  unknown_field: 'This check has changed since the page loaded. Reload the page and confirm the fields again.',
  invalid_request: 'That request was not accepted. Reload the page and try again.',
  not_ready: 'Your report is not ready yet. Wait a moment, then try again.',
  http_error: 'The service could not handle that request. Try again, or start a new check.',
  not_awaiting_input: 'This case is no longer waiting for confirmation. Return to the progress page.',
  unexpected_report_language: 'An English report is unavailable. Please try again.',
  pdf_failed: 'The PDF could not be created. Try again.',
} as const;

export type ErrorCode = keyof typeof errors;

/** User-facing text for an error; any unmapped code falls back to the generic `internal` message. */
export function errorText(error: unknown): string {
  const key = error instanceof Error ? error.message : 'internal';
  return Object.hasOwn(errors, key) ? errors[key as ErrorCode] : errors.internal;
}
