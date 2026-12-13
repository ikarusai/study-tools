# Syllabus Diff

From a checkout with Study Tools installed, compare the three synthetic exam documents.

```sh
cd studytools/examples/syllabus
study-tools diff earlier.pdf revised.pdf --notice notice.pdf
```

Chemistry Paper 2 was added for 17 May, Periods 3–4. The notice gives no room. Physics Paper 1 has two room assignments, C14 in the revised table and B07 in the notice. History Paper 1 appeared in the earlier edition and needs confirmation. Biology and Maths changed position and produce no change records.

## Bring your documents

Supply the earlier edition first, the revised edition second, and each follow-up with a separate `--notice FILE`. Use `--json` for structured results. Notices have equal standing with one another. Their argument order never breaks a tie.

- A machine-readable PDF can contain ruled tables, simple aligned columns, and text notices on the same page. PDFs with scans, complex layouts or unexplained prose may require manual review. There is no OCR.
- A UTF-8 CSV can have one row per entry, an identifying header and named detail columns. Use `ID`, or one of `Paper`, `Entry`, `Assessment`, `Assignment`, `Topic`, `Item` or `Title`. When present, `ID` takes precedence. A notice must use the same identifier. For example, an assignment table might use `Assignment,Due,Requirement`.
- A UTF-8 text file can contain a pipe-delimited or space-aligned table, or one notice per line. Text tables support the entry headers above and common labels such as `Date`, `Session`, `Room`, `Due` and `Requirement`. A CSV or ruled PDF table can carry other named columns.
- Write a notice as `Added: Chemistry Paper 2 | Date: 17 May | Session: Periods 3–4`, `Physics Paper 1 | Room: B07`, or `Cancelled: History Paper 1`. A table may instead use a `Status` column with `added`, `active`, `scheduled`, `removed`, `cancelled` or `canceled`. Leave it blank for an ordinary listing.

## Read the evidence

The engine matches identifiers across row order, capitalization and spacing. Duplicate identifiers and possible renames go to review. An explicit removal supports a removal record. A missing row gets a review item with its last listing and a reference to the revised edition that was checked. A blank field never supplies a replacement. Unparsed material that could change a candidate result puts that candidate in review.

Each JSON change carries its source edition, filename, location and extracted quote. PDF citations include a one-based page number. Ruled tables use one-based table and row numbers, including the header. For cell-based rows, the `cells` array preserves individual extracted cells and the quote uses a pipe to display column boundaries. Prose line numbers count nonblank text lines outside ruled tables on that page. CSV citations use physical file lines. A whole-document absence check has a null quote.

Check both `changes` and `review`. A `contradicted` change also has a review item containing the competing claims. The CLI displays its citations once. Dates, units of school time and room labels are returned as written.
