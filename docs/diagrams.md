# HealthTally diagrams (Phase 2)

Status: these match the implemented Phase 2 behaviour.
Phase 1 is the original flow. Phase 2 is what was added.

The overall block diagram is a separate file: [architecture.svg](architecture.svg).

![HealthTally architecture](architecture.svg)

Contents

1. [Swimlane: login, daily record, export](#1-swimlane-login-daily-record-export)
2. [Swimlane: email OTP login (Phase 1)](#2-swimlane-email-otp-login-phase-1)
3. [Swimlane: encrypted vault unlock](#3-swimlane-encrypted-vault-unlock)
4. [Swimlane: export OTP failure paths](#4-swimlane-export-otp-failure-paths)
5. [Flow: first-run setup wizard](#5-flow-first-run-setup-wizard)
6. [Structure: settings page and verification tiers](#6-structure-settings-page-and-verification-tiers)

---

## 1. Swimlane: login, daily record, export

Purple blocks are new in Phase 2, green is the existing Phase 1 flow. The three parts below are steps in one session and are not project phases. SMTP and Inbox are separate lanes on purpose: the OTP leaves the system through SMTP and only then reaches the user. Part 3 shows the email code. When email login is off (a local vault), the same step asks for the passphrase instead and the SMTP and Inbox lanes are not used.

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant S as Streamlit
    participant F as FastAPI
    participant D as Storage
    participant M as SMTP
    participant I as Inbox

    rect rgb(238, 237, 254)
    Note over U,I: Part 1 - Login (passphrase shown, Phase 2)
    U->>S: Passphrase
    S->>F: POST /api/vault/login
    F->>D: Unwrap data key
    F-->>S: Access and refresh token
    end

    rect rgb(225, 245, 238)
    Note over U,I: Part 2 - Daily record (Phase 1)
    U->>S: Daily data
    S->>F: POST record
    F->>D: Save record
    end

    rect rgb(238, 237, 254)
    Note over U,I: Part 3 - Export behind a step-up check (Phase 2)
    U->>S: Click export
    S->>F: Request step-up
    F->>M: Send OTP
    M->>I: Deliver
    I-->>U: Read code
    U->>S: Enter code
    S->>F: Verify code
    F->>D: Check OTP, grant once
    S->>F: GET export
    F->>D: Read data
    F-->>S: JSON or FHIR
    S-->>U: Download file
    end
```

---

## 2. Swimlane: email OTP login (Phase 1)

The existing flow: `login-request` returns an OTP token, `verify` takes the token plus the code and returns the access token.

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant S as Streamlit
    participant F as FastAPI
    participant D as Storage
    participant M as SMTP
    participant I as Inbox

    U->>S: Enter email
    S->>F: Login request
    F->>D: Store OTP
    F->>M: Send OTP
    M->>I: Deliver
    F-->>S: OTP token
    I-->>U: Read code
    U->>S: Enter code
    S->>F: Token + code
    F->>D: Check OTP
    F-->>S: Access token
```

Compare with the passphrase login in diagram 1: four steps, no SMTP, no network needed. This flow is only available when email login is on and the data is not encrypted.

---

## 3. Swimlane: encrypted vault unlock

Applies when data storage is SQLite + SQLCipher. The service starts locked and answers 423 until unlocked. The passphrase goes through Argon2id and unwraps a random data key; a wrong passphrase fails right there, because no password hash is stored for checking. The data key then opens the database. The same key is also stored wrapped under the recovery key. The vault locks itself again after 15 idle minutes.

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant S as Streamlit
    participant F as FastAPI
    participant E as Encrypted file

    rect rgb(238, 237, 254)
    Note over U,E: Part 1 - Start, vault is locked
    U->>S: Open app
    S->>F: Check status
    F-->>S: Vault locked
    end

    rect rgb(238, 237, 254)
    Note over U,E: Part 2 - Unlock with passphrase
    U->>S: Passphrase
    S->>F: POST /api/vault/login
    Note over F: Argon2id derives the key, unwraps the data key
    F->>E: Open with the data key
    E-->>F: Read OK
    F-->>S: Unlocked, token
    end

    rect rgb(250, 236, 231)
    Note over U,E: Part 3 - Alt, wrong passphrase
    U->>S: Wrong passphrase
    S->>F: POST /api/vault/login
    Note over F: Unwrap fails
    F-->>S: 401, then 429 with a growing wait
    S-->>U: Retry after wait, locked after 5 tries
    end
```

---

## 4. Swimlane: OTP failure paths

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant S as Streamlit
    participant F as FastAPI
    participant D as Storage

    alt Wrong code, attempts left
        U->>S: Enter code
        S->>F: Verify code
        F->>D: Count attempt
        F-->>S: Invalid, 2 left
    else Code expired after 5 minutes
        S->>F: Verify code
        F->>D: Look up OTP
        D-->>F: Not found
        F-->>S: Expired, resend
    else Third failure
        F->>D: Lock 30 min
        F-->>S: Locked
        S-->>U: Try later
    end
```

The numbers (5 minutes, 3 tries, 30 minute lock) are the defaults and can be changed in the settings file. The lock is per email address. The passphrase check has its own limit: 5 wrong tries, with a wait that doubles from 1 second.

---

## 5. Flow: first-run setup wizard

```mermaid
flowchart TD
    A["1. Setup code<br/>printed in the server console"] --> B["2. Pick a preset<br/>local, cloud, hybrid, advanced"]
    B --> C["3. Passphrase<br/>and an optional email"]
    C --> D["4. Apply<br/>create or migrate the database,<br/>create the owner, save settings"]
    D --> E["5. Recovery key<br/>shown once"]
    E --> F["6. Setup closes<br/>the setup API answers 410"]

    classDef v2 fill:#EEEDFE,stroke:#534AB7,color:#3C3489
    class A,B,C,D,E,F v2
```

Presets

| Preset | Login | Token store | Data storage |
|---|---|---|---|
| Local vault | Passphrase | LocalKV | SQLite + SQLCipher |
| Cloud connected (the Phase 1 setup) | Email OTP | Upstash | Postgres from `.env` |
| Hybrid | Passphrase + Email OTP | LocalKV | SQLite, not encrypted |
| Advanced | pick each | pick each | pick each |

Rules: choosing encrypted storage forces passphrase login and turns Email OTP login off, because an emailed code cannot derive the key. The email is optional when the passphrase is the only login; without one, the owner gets a placeholder address and the passphrase is the second check. Setup binds to localhost only and needs the one-time code printed by the server (5 wrong codes issue a new one). If applying fails, the database and settings are rolled back. The cloud preset does not test the Redis or database credentials.

---

## 6. Structure: settings page and verification tiers

The page is called Profile & Settings and has three tabs. Settings are owner-only (the first account); every user has the Profile tab.

```mermaid
flowchart TB
    subgraph Profile["Tab: Profile"]
        direction LR
        R["Name, birthday, body data"]:::sess
        M["Email change"]:::otp
        Z["Delete account"]:::sess
    end
    subgraph Security["Tab: Login and security"]
        direction LR
        L["Login methods<br/>add or remove"]:::pass
        P["Passphrase<br/>change, new key"]:::pass
        T["Token store<br/>switch, signs out"]:::sess
    end
    subgraph Data["Tab: Data"]
        direction LR
        S["Data storage<br/>shown; moving = export, then import"]:::sess
        X["Export and import<br/>JSON or FHIR"]:::otp
    end

    classDef otp fill:#FAECE7,stroke:#993C1D,color:#712B13
    classDef pass fill:#E1F5EE,stroke:#0F6E56,color:#085041
    classDef sess fill:#F1EFE8,stroke:#5F5E5A,color:#444441
```

| Colour | Verification needed | Sections |
|---|---|---|
| Orange | Email OTP | Email change, export and import |
| Green | Current passphrase | Login methods, passphrase |
| Grey | Active session only | Token store, profile fields, storage view |

Fallbacks: where no passphrase exists (email-only setup), the green tier falls back to Email OTP. When a vault has email login off (a local vault), the orange tier asks for the passphrase instead, because no code can be delivered.
