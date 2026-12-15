# Dataset C — Enterprise patient index export

## Source description

- File: `hospital_c_complex.ndjson`
- Fictional organization: a multi-site healthcare network in the New York metropolitan area (NY/NJ), United States.
- Source application: `NETWORK_MPI`, a consolidated enterprise master patient index (EMPI) export with registration, demographics, contact, provider and payer-account information.
- Snapshot cutoff: 2026-11-30 (UTC).
- Format: UTF-8 NDJSON; one complete object per line, 100 lines, 48 observed scalar leaf paths, 11 top-level properties.
- Test mix: 85 baseline records, 10 designated valid edge cases, 5 deliberately invalid records. Baseline records can also naturally contain optional or repeated data.
- All persons, identifiers, facilities, street addresses and payer/provider codes are synthetic. City/state/ZIP combinations are representative real geographic values; no address deliverability is implied. Emails use `example.invalid`; string telephone values use the NANPA fictional 555-0100–0199 range. No real patient records were used.
- This is an invented proprietary schema, not a vendor-specific export. No destination schema is assumed. It is intended for offline engineering tests.

## Structural conventions

`[]` denotes an array element in a field path, not a literal JSON key. A required field is required by this fictional source contract, not by any external standard. Required arrays may be empty unless explicitly restricted. Optional values can be null or absent only as specified below. Dates use ISO `YYYY-MM-DD` except the date of birth, which is stored as integer components. Timestamps use UTC ISO 8601 with `Z`.

## Field dictionary

### Record and facility registrations

| Path | Expected type | Requirement / meaning |
|---|---|---|
| `enterprisePatientKey` | string | Required; unique enterprise-level patient key, `EMPI-` + eight digits |
| `sourceSystem` | string | Required; `NETWORK_MPI` |
| `facilityRegistrations` | array of objects | Required; at least one registration; may include closed registrations |
| `facilityRegistrations[].facilityCode` | string | Required; one of `NYC01`–`NYC05`; fictional site code |
| `facilityRegistrations[].medicalRecordNumber` | string | Required; facility-specific MRN; namespace is the facility |
| `facilityRegistrations[].registrationStatus` | string | Required; `OPEN` or `CLOSED` |

The pair `(facilityCode, medicalRecordNumber)` must be unique within a patient record and must not belong to another patient in this export. A closed registration is retained as history; it does not necessarily mean the enterprise record is inactive. Facility codes are identifiers, not actual hospital names.

### Identity profile

| Path | Expected type | Requirement / meaning |
|---|---|---|
| `identityProfile` | object | Required |
| `identityProfile.legalName` | object | Required; latest recorded legal name |
| `identityProfile.legalName.first` | string | Required, nonblank |
| `identityProfile.legalName.middle` | string | Optional; null or absent allowed |
| `identityProfile.legalName.last` | string | Required, nonblank |
| `identityProfile.previousNames` | array of objects | Optional; can be absent or empty; historical names ordered oldest to newest |
| `identityProfile.previousNames[].first` | string | Required within an entry |
| `identityProfile.previousNames[].last` | string | Required within an entry |
| `identityProfile.previousNames[].validUntil` | string (date) | Required; last recorded validity date for that name |
| `identityProfile.birthDetails` | object | Required; all three integer components must form a real calendar date |
| `identityProfile.birthDetails.year` | integer | Four-digit birth year |
| `identityProfile.birthDetails.month` | integer | 1–12 |
| `identityProfile.birthDetails.day` | integer | Valid day in the given month/year |
| `identityProfile.administrativeSexCode` | integer | Required; see code dictionary |
| `identityProfile.maritalCode` | string | Required; see code dictionary |
| `identityProfile.ethnicityDescription` | string | Required; self-reported/source-recorded descriptor or unknown/declined |

Historical name records do not contain a start date or middle name. Do not infer them. Administrative sex is the fictional registration-system classification, not a statement about sex assigned at birth or gender identity.

### Communication channels

| Path | Expected type | Requirement / meaning |
|---|---|---|
| `communicationChannels` | array of objects | Required; empty allowed |
| `communicationChannels[].channelCode` | string | Required; `CELL`, `HOME`, `WORK`, `EMAIL` |
| `communicationChannels[].destination` | string | Required; telephone number or email according to channel |
| `communicationChannels[].priority` | integer | Required; 1 is highest preference; unique within the patient's channels |
| `communicationChannels[].verified` | boolean | Required; source recorded confirmation of the contact value |

Verification is a synthetic administrative flag, not evidence of actual contact verification. A non-verified channel is not inherently invalid.

### Residency history

| Path | Expected type | Requirement / meaning |
|---|---|---|
| `residencyHistory` | array of objects | Required; empty allowed; latest address first |
| `residencyHistory[].category` | string | Required; `RESIDENTIAL` or `PREVIOUS` |
| `residencyHistory[].streetComponents` | array of strings | Required; one or more ordered address lines |
| `residencyHistory[].municipality` | string | Required; city or postal locality |
| `residencyHistory[].regionCode` | string | Required; US state abbreviation, NY or NJ in this export |
| `residencyHistory[].postal` | string | Required; 5-digit ZIP or ZIP+4; preserve leading zeros |
| `residencyHistory[].nation` | string | Required; `US` in this export |
| `residencyHistory[].effectiveFrom` | string (date) | Required; start of recorded occupancy period |
| `residencyHistory[].effectiveTo` | string (date) or null | Required property; null means no recorded end date |

At most one open-ended residency entry is expected. Date ranges do not overlap; the end date is inclusive. History can begin before the enterprise record was created because legacy data may have been migrated. A missing address does not mean the patient is homeless.

### Language preferences

| Path | Expected type | Requirement / meaning |
|---|---|---|
| `languagePreferences` | array of objects | Required; empty means no preference recorded |
| `languagePreferences[].description` | string | Required; language description, not a standardized terminology code |
| `languagePreferences[].preferenceOrder` | integer | Required; 1 = highest preference; consecutive unique values |

### Related individuals

| Path | Expected type | Requirement / meaning |
|---|---|---|
| `relatedIndividuals` | array of objects | Optional; empty or absent allowed |
| `relatedIndividuals[].relationshipCode` | string | Required; see code dictionary |
| `relatedIndividuals[].personDetails` | object | Required within entry |
| `relatedIndividuals[].personDetails.first` | string | Required; related person's given name |
| `relatedIndividuals[].personDetails.last` | string | Required; related person's surname |
| `relatedIndividuals[].contactNumbers` | array of objects | Required within entry; empty allowed |
| `relatedIndividuals[].contactNumbers[].category` | string | Required; `MOBILE`, `HOME`, `WORK` |
| `relatedIndividuals[].contactNumbers[].number` | string | Required; phone number, not a numeric quantity |
| `relatedIndividuals[].emergencyContact` | boolean | Required; emergency-contact designation |

More than one related person can be designated as an emergency contact. Not every related person is an emergency contact. This section deliberately exercises nested collection scopes.

### Care assignments and payer accounts

| Path | Expected type | Requirement / meaning |
|---|---|---|
| `careAssignments` | array of objects | Optional; empty or absent allowed |
| `careAssignments[].providerKey` | string | Required; fictional internal provider key |
| `careAssignments[].role` | string | Required; `PRIMARY_CARE` or `SPECIALIST` |
| `careAssignments[].facilityCode` | string | Required; facility must be represented in the patient's registrations |
| `payerAccounts` | array of objects | Optional; empty or absent allowed |
| `payerAccounts[].payerCode` | string | Required; fictional payer identifier |
| `payerAccounts[].memberNumber` | string | Required; synthetic member identifier |
| `payerAccounts[].coverageStatus` | string | Required; `CURRENT` or `TERMINATED` |

These are administrative associations, not complete practitioner, insurance policy, eligibility, billing or clinical records. Historical assignments may remain recorded. Absence of a payer account does not establish uninsured status. Payer codes: `TEST-COMMERCIAL-01`, `TEST-COMMERCIAL-02`, `TEST-COMMERCIAL-03`, `TEST-MEDICAID-01`, `TEST-MEDICARE-01`.

### Record management

| Path | Expected type | Requirement / meaning |
|---|---|---|
| `recordManagement` | object | Required |
| `recordManagement.lifecycleState` | string | Required; `OPEN`, `INACTIVE`, `MERGED` |
| `recordManagement.deathIndicator` | integer | Required; 0 = no death recorded, 1 = death recorded |
| `recordManagement.createdAt` | string (timestamp) | Required; creation of enterprise record |
| `recordManagement.modifiedAt` | string (timestamp) | Required; last modification, not earlier than creation |
| `recordManagement.revisionNumber` | integer | Required; positive internal revision number |

An inactive or merged record is not inherently invalid. Merged records are retired identifiers; the surviving record is not included in this export contract and must not be inferred. A zero death indicator does not independently confirm that a person is alive. Deceased or merged records have closed facility registrations in this dataset.

## Internal code dictionary

| Field | Code | Source meaning |
|---|---|---|
| administrativeSexCode | 1 | Male |
| administrativeSexCode | 2 | Female |
| administrativeSexCode | 3 | Other recorded administrative classification |
| administrativeSexCode | 9 | Unknown/not recorded |
| maritalCode | SGL | Single |
| maritalCode | MAR | Married |
| maritalCode | DIV | Divorced |
| maritalCode | WID | Widowed |
| maritalCode | UNK | Unknown |
| ethnicityDescription | Hispanic or Latino; Not Hispanic or Latino; Unknown; Declined to answer | Source-recorded ethnicity descriptors |
| registrationStatus | OPEN; CLOSED | Open or closed site registration |
| lifecycleState | OPEN; INACTIVE; MERGED | Active enterprise record, inactive record, retired merged record |
| channelCode | CELL; HOME; WORK; EMAIL | Mobile phone, home phone, work phone, electronic mail |
| category (residency) | RESIDENTIAL; PREVIOUS | Current or prior residential address |
| relationshipCode | SPS; CHD; SIB; FRD; PAR | Spouse, child, sibling, friend, parent |
| category (related person's phone) | MOBILE; HOME; WORK | Mobile, home, work phone |
| role | PRIMARY_CARE; SPECIALIST | Primary care or specialist assignment |
| coverageStatus | CURRENT; TERMINATED | Recorded coverage current or terminated |
| deathIndicator | 0; 1 | No death recorded; death recorded |

## Test manifest — separate from source data

These labels are for QA only; they do not appear in the NDJSON. The expected outcome is based on the fictional source contract, not external conformance validation. Ingesting without strict validation may result in different outcomes.

### Valid edge cases (10)

| Line | Enterprise patient key | Scenario |
|---:|---|---|
| 4 | EMPI-00012894 | Empty contact, address and related-person arrays |
| 13 | EMPI-00012903 | Unicode, accent marks, curly apostrophe and hyphen in legal name |
| 22 | EMPI-00012912 | Explicit unknown demographic codes and empty language preferences |
| 30 | EMPI-00012920 | Newborn, parent contact, no personal communication channels, no payer/provider assignment |
| 43 | EMPI-00012933 | Centenarian born on valid leap day (1924-02-29) |
| 52 | EMPI-00012942 | NJ ZIP+4 with leading zero and three address lines |
| 61 | EMPI-00012951 | Deceased, inactive, closed site registrations and terminated coverage where present |
| 73 | EMPI-00012963 | Optional middle name, previous names and entire related/provider/payer collections absent |
| 85 | EMPI-00012975 | Retired merged record with closed registrations |
| 94 | EMPI-00012984 | Related person with empty phone array alongside emergency contact with three numbers; verified/unverified channels |

### Faulty records (5)

| Line | Enterprise patient key | Exact fault | Expected source check |
|---:|---|---|---|
| 10 | EMPI-00012900 | `facilityRegistrations[0].medicalRecordNumber` is null | Reject required identifier missing inside array |
| 36 | EMPI-00012926 | `identityProfile.birthDetails` = year 1987, month 2, day 30 | Reject impossible composite calendar date |
| 56 | EMPI-00012946 | `communicationChannels[0].channelCode` = `FAXX` | Reject unsupported code inside array |
| 80 | EMPI-00012970 | `relatedIndividuals[0].contactNumbers[1].number` = integer `2125550101` | Reject wrong scalar type inside doubly nested arrays |
| 98 | EMPI-00012988 | Duplicate of first registration appended to `facilityRegistrations` | Reject repeated facility/MRN pair within a record |

Expected: 95 accepted, 5 rejected at record granularity. Do not silently drop an invalid array element unless an explicitly different error policy is configured. All 100 lines are syntactically valid JSON. No deliberately malformed JSON is included.

## Verification and limitations

Programmatic checks performed: UTF-8 JSON round trip, 100 unique enterprise keys, required facility identifiers, cross-patient MRN ownership, duplicate registration detection, date construction, chronological audit and history dates, address date ordering and postal shape, supported channel/sex/marital codes, priority uniqueness, language preference ordering, nested telephone scalar type and fictional telephone/email patterns, care assignment site membership, closed registrations for deceased/merged records. Exactly the five designated records triggered the five intended source check failures.

Validation is a purpose-built test pass, not exhaustive clinical, address, payer or provider verification. No patient matching algorithm has been run. Provider and payer masters, cross-resource references, and merged-record survivor links are out of scope. Spark schema inference can coerce the deliberately numeric nested telephone value; inspect raw JSON types before coercion when testing that case. Source-code dictionaries are fictional and must be interpreted as supplied rather than guessed from the codes.

## Context references (design inspiration only)

- US Office of the National Coordinator for Health Information Technology, patient identity and record matching: https://healthit.gov/standards-and-technology/patient-identity-and-patient-record-matching
- Research on MPI discrepancies and multiple facility MRNs: https://pmc.ncbi.nlm.nih.gov/articles/PMC4832129/
- North American Numbering Plan Administrator, reserved fictional 555 line numbers: https://www.nanpa.com/numbering/555-line-numbers
