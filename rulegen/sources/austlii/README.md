# AustLII copies for V7 (second copy of the text)

`rulegen/verify/text_copies.py` (V7) compares the text we parsed from the authorised DOCX with a
second, independent copy of the same provision from AustLII. AustLII sits behind a Cloudflare bot
challenge (on 2026-10-03 even `robots.txt` returned HTTP 403 to an identified client), so these
copies are **saved by hand**, never fetched automatically.

## How to add one

1. Open the provision on AustLII in a browser (e.g. the Residential Tenancies Act 1997 consolidation,
   section 44, or the Residential Tenancies Regulations 2021, regulation 17).
2. Copy the provision's text: heading, subsections and any notes. Extra AustLII material is fine;
   the check only requires that every line of our parsed text appears, in order.
3. Save it as UTF-8 to

       rulegen/sources/austlii/<act_id>/s<section_id>.v<version_label>.txt

   with **the AustLII URL on the first line**. `act_id`, `section_id` and `version_label` are
   exactly the ones in the value's quote (see the evidence file, `values.<name>.quote`). Example:
   `rulegen/sources/austlii/rta1997vic/s44.v111.txt`.
4. Re-run `python -m rulegen all` (or `make rulegen`). V7 flips from `inconclusive` to `passed`
   or `failed` for every value quoted from that provision and version.

The files needed today are listed in `rulegen/out/report.md` and in each evidence file's V7 entry.
