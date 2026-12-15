# Hospital B — Source data dictionary and test notes

**Dataset:** `hospital_b_nested.ndjson`  
**Snapshot:** 2026-12-14  
**Source:** Fictional patient administration system (PAS) operated by an English hospital group in Greater London.  
**Format:** UTF-8 NDJSON, one JSON object per line; 100 records; 35 possible scalar leaf paths; nested objects to three key levels; no arrays.

This is a simulated internal application export, not an NHS PDS export, an actual vendor schema, or a demographic sample of the UK population. All people, provider identities, registration sites and full street addresses are invented. Town/postcode combinations are representative and not validated as deliverable addresses. No real patient data was used. No target-specific fields or mappings are embedded in the source.

NHS numbers use the reserved synthetic `999` prefix, are strings of ten digits, and have generated modulus-11 check digits except for one deliberately corrupt record. They are not claimed to be allocated test identities: do not use them to query or update live NHS systems. Telephone numbers use Ofcom's fictional London and mobile ranges; emails use `example.invalid`. GP and hospital codes are local fictional identifiers, not real ODS codes.

## Source field definitions

Required means mandatory under this fictional PAS contract. Optional values may be null or absent; designated optional strings may also be blank. Mandatory children of an optional object are required only when the object exists and is not null. Field types below describe raw JSON, before schema inference or coercion.

### Record identity and national registration

| Path | Type | Required | Meaning / format |
|---|---|---|---|
| patientNumber | string | Yes | Unique local PAS identifier, `PAS-` plus six digits; independent of NHS number. |
| hospitalCode | string | Yes | Local registration facility code. |
| nationalRegistration | object | Yes | National identity matching information. |
| nationalRegistration.nhsNumber | string | Conditional | Ten digits in reserved synthetic range; modulus-11 checksum required when present. Null allowed when not traced. |
| nationalRegistration.verificationStatus | string | Yes | Local NHS identity verification status. |

### Personal details

| Path | Type | Required | Meaning / format |
|---|---|---|---|
| personalDetails | object | Yes | Recorded patient demographics. |
| personalDetails.title | string | No | Recorded title (Mr, Mrs, Ms, Miss, Dr); not used to infer sex. |
| personalDetails.forename | string | Yes | Given name; Unicode and punctuation permitted. |
| personalDetails.middleName | string | No | Middle name; Unicode, blank, null or absent permitted. |
| personalDetails.surname | string | Yes | Family name; Unicode and punctuation permitted. |
| personalDetails.dateOfBirth | string | Yes | UK `dd/MM/yyyy`; actual calendar date no later than registration. |
| personalDetails.administrativeSex | string | Yes | Local administrative sex display value; see code dictionary. |
| personalDetails.maritalStatus | string | Yes | Recorded marital status; Not applicable used for minors. |

### Residence

| Path | Type | Required | Meaning / format |
|---|---|---|---|
| residentialDetails | object | No | Usual recorded residential address; null if unavailable. |
| residentialDetails.buildingNumber | string | Yes | Building number/designator, e.g. `42`, `12A`. |
| residentialDetails.streetName | string | Yes | Fictional street name. |
| residentialDetails.town | string | Yes | Postal town. |
| residentialDetails.county | string | No | County/area display name; may be blank. |
| residentialDetails.postcode | string | Yes | Uppercase UK postcode with one space, e.g. `SW9 8HE`; format checked, not address existence. |
| residentialDetails.country | string | Yes | Country display value, `United Kingdom` in this extract. |

### Contact and communication

| Path | Type | Required | Meaning / format |
|---|---|---|---|
| contactDetails | object | Yes | Personal or household contact channels; all can be unavailable. |
| contactDetails.mobileNumber | string | No | Mobile telephone, synthetic `+44 7700 900xxx`. |
| contactDetails.landlineNumber | string | No | Home/household landline, synthetic `+44 20 7946 0xxx`. |
| contactDetails.emailAddress | string | No | Email under `example.invalid`; blank/null/absent permitted. |
| contactDetails.preferredMethod | string | No | Local communication preference; must correspond to an available channel if provided. |
| communicationPreferences | object | Yes | Language and interpreting needs. |
| communicationPreferences.spokenLanguage | string | No | Preferred spoken language as a display name. |
| communicationPreferences.interpreterRequired | boolean | No | JSON true/false; null when unknown, not equivalent to false. |

### Next of kin and GP registration

| Path | Type | Required | Meaning / format |
|---|---|---|---|
| nextOfKin | object | No | Recorded next of kin/contact person; not necessarily legal decision-maker. |
| nextOfKin.fullName | string | Yes | Contact's full name as free text; no assumption about splitting names. |
| nextOfKin.relationshipDescription | string | Yes | Local relationship display value. |
| nextOfKin.telephoneNumber | string | Yes | Synthetic mobile telephone. |
| gpRegistration | object | No | Registered general practice details; null when not recorded. |
| gpRegistration.practiceCode | string | Yes | Fictional practice identifier, `TEST-GP-xxx`. |
| gpRegistration.practiceName | string | Yes | Fictional general practice display name. |
| gpRegistration.doctorReference | string | No | Local clinician key, `GP-` plus six digits; may be null if practice only is recorded. No provider master supplied. |

### Record administration

| Path | Type | Required | Meaning / format |
|---|---|---|---|
| administration | object | Yes | Internal PAS record management metadata. |
| administration.recordStatus | string | Yes | Local record lifecycle state. |
| administration.isDeceased | boolean | Yes | Recorded death indicator; independent of lifecycle but deceased patients cannot be CURRENT under this fictional PAS policy. |
| administration.registrationDate | string | Yes | Original local registration date, `dd/MM/yyyy`; not earlier than birth. |
| administration.lastModified | string | Yes | UTC timestamp, ISO 8601 `yyyy-MM-ddTHH:mm:ssZ`; date on/after registration and no later than snapshot. |
| administration.audit | object | No | Internal audit metadata, not patient demographics. |
| administration.audit.lastModifiedBy | string | Yes | Fictional application operator ID `PAS-USER-xxx`. |
| administration.audit.entryChannel | string | Yes | Local source workflow for last entry/update. |

## Local code dictionaries

| Field | Values and meanings |
|---|---|
| hospitalCode | `LON01` East London site; `LON02` North London site; `LON03` South London site. All fictional. |
| verificationStatus | `VERIFIED` Number recorded and marked verified in the simulated source; `UNVERIFIED` Number recorded but identity match not confirmed; `NOT_TRACED` No number recorded, null required. A verified flag does not imply a real NHS identity check occurred for this synthetic data. |
| administrativeSex | `Male`, `Female`, `Not known` (not recorded), `Indeterminate` (local classification indeterminate). These are local display values, not a national code set and not gender identity. |
| maritalStatus | `Single`, `Married`, `Divorced`, `Widowed`, `Civil partnership`, `Not recorded`, `Not applicable`. |
| preferredMethod | `SMS` mobile text; `Email` email; `Telephone` mobile or landline; `Post` recorded residential address; null no recorded preference. |
| spokenLanguage | English, Polish, Urdu, Bengali, Arabic, Punjabi, Spanish, Romanian, Portuguese, Somali; null unknown. Language and interpreter requirement are distinct. |
| relationshipDescription | `Spouse`, `Partner`, `Parent`, `Sibling`, `Adult child`, `Friend`. |
| recordStatus | `CURRENT` active registration, `INACTIVE` inactive registration, `MERGED` retired following duplicate reconciliation (successor outside this extract). |
| entryChannel | `RECEPTION` staff entry at reception; `PATIENT_PORTAL` patient-provided details; `MIGRATION` imported legacy records; `BACK_OFFICE` administrative update. |

### Source validation details

- For an NHS number, multiply the first nine digits by weights 10 down to 2; subtract the sum modulo 11 from 11. A result of 11 maps to 0; a result of 10 is invalid; otherwise the result must match the final digit. This dataset additionally requires the synthetic 999 prefix. National identity verification status must agree with whether a number is present.
- An NHS number is not mandatory for an untraced patient. Local patient numbers remain mandatory and unique.
- Dates and timestamps must satisfy the formats and ordering described above. Unknown optional information and inactive/merged records are valid.
- If a residential address, next-of-kin object, GP object or audit object is present, its required child fields must exist. An entirely absent or null optional object is allowed.
- Preserve JSON types before parsing into a typed table. In particular, the string `"false"` is not the JSON boolean `false`.

## Test oracle — separate from dataset

85 ordinary records + 10 deliberate valid edge cases + 5 deliberately faulty records = 100. Ordinary records also have routine optional null values. There are no classifications or test labels in the source JSON.

### Valid edge cases — accept under source rules

| patientNumber | Scenario |
|---|---|
| PAS-002875 | Untraced NHS number (null), no GP registration; local patient number remains valid. |
| PAS-002883 | Unicode accents, curly apostrophe and hyphen in recorded name. |
| PAS-002892 | Unknown administrative sex/marital status and null language/interpreter requirement. |
| PAS-002900 | Newborn registered on date of birth; no NHS number or personal electronic contact; parent contact present. |
| PAS-002913 | Centenarian with a valid leap-day birth date (29/02/1924). |
| PAS-002922 | Null residential address and GP details; valid mobile communication channel. |
| PAS-002931 | Deceased patient with inactive record, no GP or preferred contact method. |
| PAS-002943 | Blank optional middle name, county and email. |
| PAS-002955 | Merged historical local record with unverified national number. |
| PAS-002964 | Optional child properties and entire optional next-of-kin/audit objects omitted. |

### Faulty cases — reject or quarantine under strict source validation

| patientNumber | Fault path | Fault |
|---|---|---|
| PAS-002880 | nationalRegistration.nhsNumber | Invalid checksum on a ten-digit synthetic NHS number. |
| PAS-002906 | personalDetails.dateOfBirth | Impossible calendar date `31/04/1987`. |
| PAS-002926 | personalDetails.surname | Required nested field omitted. |
| PAS-002950 | communicationPreferences.interpreterRequired | String `"false"` instead of a JSON boolean. |
| PAS-002968 | administration.lastModified | Update date precedes initial registration date. |

Expected outcome under the fictional contract: 95 accepted and 5 rejected. Each faulty record contains one designated source validation failure. All 100 lines are valid JSON; malformed JSON is intentionally excluded. A generic permissive Spark reader may coerce or lose type distinctions, so check the boolean fault using raw JSON when testing strict input validation. The output has not been transformed or checked against FHIR or any regional profile. Provider resolution would need a separate reference dataset.

## UK references used for realism

- NHS England, Personal Demographics Service: https://digital.nhs.uk/services/personal-demographics-service — demographic information and national identity context.
- NHS England, The NHS number: https://www.england.nhs.uk/long-read/the-nhs-number-2/ — NHS identifier and GP registration context.
- NHS England, Synthetic data in live environments: https://digital.nhs.uk/services/e-referral-service/document-library/synthetic-data-in-live-environments — reserved synthetic 999 prefix; this dataset is offline synthetic test data, not allocated live test records.
- Ofcom, Telephone numbers for use in TV and radio drama programmes: https://www.ofcom.org.uk/phones-and-broadband/phone-numbers/numbers-for-drama — London 020 7946 and mobile 07700 900 fictional ranges.

These references informed the simulated fields and safe identifiers; they do not define this fictional PAS schema or its local codes.
