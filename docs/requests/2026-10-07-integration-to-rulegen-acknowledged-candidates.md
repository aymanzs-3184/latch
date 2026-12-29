# Request: review the flagged neighbouring sections for the rent-increase rules (integration → rulegen)

**From:** integration (Tom) · **To:** rulegen (bundle B) · **Date:** 2026-10-07 · **Priority:** high

## What we need
Every rule is held off by `unexpected_candidates`: provisions whose heading looks related but
are not in the rule's source set. Each one must either join the source set or be listed under
`acknowledged:` in `rulegen/targets.yaml` with a reason. Below is a **draft** for the two
rent-increase rules (the closest to enabling). Each reason was checked against the
section's heading, and the starred ones against its text. A reviewer must confirm before it goes in.

## Needs a decision first: s 539 (COVID-19 rent freeze)
`rta1997vic s539` "Suspension of rent increases—tenancy agreements" (text read 2020-09-01):
"(1) A landlord must not increase rent payable under a tenancy agreement. (2) A landlord must
not give a notice of a proposed rent increase under section 44(1) to a tenant."
This is **not** a neighbour: during the emergency period (2020–21) it overrides both
rent-increase rules. Options:
1. Acknowledge it as out of scope and record the limit: "increases dated in the COVID-19
   suspension period are not assessed correctly". Simple, but a known gap.
2. Model it: a `not_applicable_when` / extra breach condition for that window. Correct, more work.

The parallel freezes (s552 rooming houses, s562 caravan parks, s572 Part 4A parks, s585 SDA)
are other tenancy types and can be acknowledged whichever option is chosen.

## Draft (excluding s 539)

```yaml
  vic.rent_increase.frequency:
    acknowledged:
      rta1997vic/34A: "additional bond on 5+ year leases; about bond, not how often rent rises"  # *
      rta1997vic/552: "COVID-19 rent freeze for rooming houses; different tenancy type"  # *
      rta1997vic/562: "COVID-19 rent freeze for caravan parks; different tenancy type"
      rta1997vic/572: "COVID-19 rent freeze for Part 4A parks; different tenancy type"
      rta1997vic/585: "COVID-19 rent freeze for SDA residents; different tenancy type"

  vic.rent_increase.notice_period:
    acknowledged:
      rta1997vic/34A: "additional bond on 5+ year leases; 120-day bond notice, not rent"  # *
      rta1997vic/552: "COVID-19 rent freeze for rooming houses; different tenancy type"  # *
      rta1997vic/562: "COVID-19 rent freeze for caravan parks; different tenancy type"
      rta1997vic/572: "COVID-19 rent freeze for Part 4A parks; different tenancy type"
      rta1997vic/585: "COVID-19 rent freeze for SDA residents; different tenancy type"
      rta1997vic/265: "excessive-rent order and notices to vacate; not a rent-increase notice"
      rta1997vic/275: "rent owed when an agreement ends without notice"
      rta1997vic/287: "renting after a notice (rooming houses); not a rent-increase notice"
      rta1997vic/298: "rent or hiring charge owed on termination without notice"
      rta1997vic/313: "caravans/sites after a notice; different tenancy type"
      rta1997vic/425: "notice of assignment or transfer by the renter"
      rta1997vic/78: "repair notice from the rental provider"
      rta1997vic/91ZZU: "challenging a notice to vacate (family violence)"
      rtr2008vic/9: "form of notice to vacate"
      rtr2008vic/18: "form of notice to vacate"
      rtr2008vic/13: "tenant's statement of rights, possession for rent arrears"
      rtr2008vic/23: "tenant's statement of rights, possession for rent arrears"
      rtr2019vic/28: "form of notice to vacate"
      rtr2019vic/33: "tenant's statement of rights, possession for rent arrears"
```

Key format: `targets.yaml` reads `acknowledged` as a map and `discover.py` matches
`"<act_id>/<section_id>"`. Check that the regulation ids are spelled as `discover` writes them.

## Not covered here
The bond rules' flags (s 213A, s 409, s 428, the RTBA receipt regulations, …) are not drafted.
Those rules are also blocked by V10 and `structural_change`.

## Resolved (2026-10-17)
Every flagged neighbour of the two rent-increase rules (and of the bond rules) is now in
`acknowledged:` in `rulegen/targets.yaml` with a reason (D21). The s 539 question was settled
both ways it allowed: D21 cut 2020-03-29 → 2021-03-28 out of both s 44 rules as a displaced
period (option 1's honest `not_assessed`, never a false "compliant"), and IMPLEMENTATION_PHASES
P2 modelled the prohibition itself as a new rule, `vic.rent_increase.covid_suspension`
(option 2; D23). The parallel freezes (s 552, 562, 572, 585) are acknowledged as other tenancy
types. These resolutions are AI analysis of the statutory text, not a person's or a lawyer's
review; a reviewer should still confirm them.
