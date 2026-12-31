# Architecture: AI phone agent for restaurants

An AI answers a restaurant's phone, takes takeaway orders and answers questions about the
food. Staff can call the same number from the owner's phone to change the menu by voice.

Two AIs share the work:
- **GPT-Live (OpenAI)** is the voice. It talks with the caller in real time, over the phone line.
- **Claude (Anthropic)** is the backend brain. It reads and changes the database, and saves
  the order after the call.

Python sits in the middle and is the only part that touches the database.


## 1. The big picture

```mermaid
flowchart LR
    caller(["📞 Caller"])

    subgraph phone ["Phone network"]
        zadarma["Zadarma<br/>Swedish number<br/>forwards to SIP URI"]
    end

    subgraph openai ["OpenAI"]
        live["GPT-Live<br/>voice: Nader<br/>talks with the caller"]
    end

    subgraph server ["Our server: Python / FastAPI"]
        app["app.py<br/>webhook + sideband"]
        ai["ai.py<br/>Claude loop + tools"]
        menu["menu_and_data.py<br/>menu + notes as JSON"]
        db["db.py<br/>all SQL"]
    end

    subgraph anthropic ["Anthropic"]
        claude["Claude<br/>Sonnet: questions, staff changes<br/>Haiku: order check after the call"]
    end

    subgraph mysql ["MySQL"]
        users[("users<br/>restaurants, admins")]
        static[("&lt;r&gt;_static<br/>the menu")]
        dynamic[("&lt;r&gt;_dynamic<br/>notes + orders")]
    end

    caller <-->|"voice"| zadarma
    zadarma <-->|"SIP over TLS<br/>+ SRTP audio"| live
    live -->|"1 webhook:<br/>a call is coming"| app
    app -->|"2 accept + instructions<br/>+ menu JSON"| live
    live <-->|"3 sideband WebSocket:<br/>transcript, handovers"| app
    app --> ai
    ai <-->|"messages + tools"| claude
    app --> menu
    menu --> db
    ai --> db
    app --> db
    db --> users
    db --> static
    db --> dynamic
```

**Audio never passes through our server.** It goes straight between Zadarma and OpenAI.
Our Python only receives text events (the transcript and handovers) and sends text back.

**Neither AI touches the database.** Claude asks for a change through a tool, and Python
runs the SQL. Web search runs on Anthropic's servers.


## 2. One call, step by step

```mermaid
sequenceDiagram
    autonumber
    actor C as Caller
    participant Z as Zadarma
    participant L as GPT-Live
    participant P as Python (app.py)
    participant DB as MySQL
    participant CL as Claude

    C->>Z: dials the restaurant
    Z->>L: SIP INVITE to sip:proj_…@sip.api.openai.com
    L->>P: webhook live.transport.incoming (signed)
    P->>P: check signature, skip duplicates
    P->>DB: which restaurant? (P-Called-Party-ID)
    P->>DB: staff? caller number = owner's main phone *
    P->>DB: load menu, notes, this caller's orders (last hour)
    P->>L: accept: instructions + voice + menu JSON + delegation "client"
    P->>L: open sideband WebSocket

    loop the conversation
        C->>L: speaks
        L->>C: answers from the menu JSON
        L-->>P: input / output transcript (saved in call["transcript"])
    end

    opt GPT-Live can't answer (allergy, data question, staff change)
        L-->>P: session.delegation.created
        P->>CL: question + menu + chat (Sonnet)
        opt staff change
            CL-->>P: tool_use change_database (SQL)
            P->>DB: send_sql runs it
            P->>CL: tool_result: rows changed
        end
        CL-->>P: answer text
        P-->>L: session.commentary.append
        L->>C: says it in its own words
    end

    C->>L: hangs up
    L-->>P: session.closed
    P->>CL: whole transcript, endcall (Haiku + submit_order)
    CL-->>P: submit_order: dishes, quantities, notes, name
    P->>DB: save_order: prices from the database, INSERT into orders
```

\* The staff check by the owner's main phone is designed, not yet pushed to this repo.
Until then, the role comes from `users.restaurants.role`.


## 3. The data

Each restaurant has **two databases**, plus one shared `users` database for all restaurants.

```mermaid
erDiagram
    restaurants {
        int id PK
        varchar phone_number UK "the AI number"
        varchar restaurant "e.g. roma"
        enum role
    }
    admins {
        int id PK
        varchar email UK
        varchar password_hash
        varchar restaurant
        varchar mainphone "owner's phone = staff"
    }

    dishes {
        int id PK
        varchar name UK
        varchar category
        int price
        bool available
    }
    shared_items {
        int id PK
        varchar name UK "sauces, doughs, bases"
        bool available
    }
    ingredients {
        int id PK
        varchar name UK
        bool available
    }
    dish_n_shared_items {
        int dish_id FK
        int shared_item_id FK
        bool removable
    }
    dish_n_ingredients {
        int dish_id FK
        int ingredient_id FK
        bool removable
    }
    shared_item_n_ingredients {
        int shared_item_id FK
        int ingredient_id FK
        bool removable
    }

    dishes ||--o{ dish_n_shared_items : uses
    shared_items ||--o{ dish_n_shared_items : "used in"
    dishes ||--o{ dish_n_ingredients : has
    ingredients ||--o{ dish_n_ingredients : "added to"
    shared_items ||--o{ shared_item_n_ingredients : "made of"
    ingredients ||--o{ shared_item_n_ingredients : "inside"

    notes {
        int id PK
        varchar topic
        text note
        datetime valid_until
    }
    orders {
        int id PK
        varchar name
        text dish "the whole order as text"
        int amount "total, from DB prices"
        text note
        varchar phone "caller's number"
        datetime time
    }
```

| Database | Tables | Who writes |
|---|---|---|
| `users` | `restaurants`, `admins` | the admin portal, at registration |
| `<r>_static` | `dishes`, `shared_items`, `ingredients`, 3 link tables, view `dish_status` | the admin portal (menu setup), Claude on staff calls |
| `<r>_dynamic` | `about`, `menu_notes`, `faq`, `other`, `conversations` (notes), `orders` | Claude on staff calls (notes), `save_order` (orders) |

`notes` in the diagram stands for the five note tables, which all have the same columns.

## Network and infrastructure

The app runs on my laptop. The database runs in AWS, in a private subnet. Two tunnels
connect them to the rest of the world, and both are opened **from** the laptop.

flowchart LR
    subgraph internet ["Internet"]
        zadarma["Zadarma<br/>SIP provider"]
        openai["OpenAI<br/>api.openai.com<br/>sip.api.openai.com"]
        ngrok["ngrok edge<br/>https://&lt;id&gt;.ngrok-free.app"]
        anthropic["Anthropic<br/>api.anthropic.com"]
    end

    subgraph home ["Home network: NAT router, no open ports"]
        subgraph laptop ["Laptop"]
            agent["ngrok agent"]
            app["FastAPI<br/>127.0.0.1:8000"]
            wg0["WireGuard<br/>interface wg0"]
        end
    end

    subgraph vpc ["AWS VPC"]
        subgraph pub ["Public subnet"]
            bastion["Bastion<br/>WireGuard endpoint"]
        end
        subgraph priv ["Private subnet"]
            mysql[("MySQL<br/>10.0.1.84:3306<br/>no public IP")]
        end
    end

    zadarma <-->|"SIP/TLS 5061<br/>+ SRTP"| openai
    openai -->|"1 webhook"| ngrok
    ngrok -->|"2 back down the tunnel<br/>the agent opened"| agent
    agent -->|"3 localhost"| app
    app -->|"HTTPS + WSS<br/>outbound"| openai
    app -->|"HTTPS<br/>outbound"| anthropic
    app -->|"TCP 3306"| wg0
    wg0 ==>|"encrypted UDP"| bastion
    bastion -->|"TCP 3306<br/>inside the VPC"| mysql














## 4. Customer or staff

| | Customer | Staff |
|---|---|---|
| Who | anyone else | the owner's main phone (`admins.mainphone`) * |
| GPT-Live gets | menu + notes + this caller's orders | the same + `conversations` |
| Claude's tools | `submit_order`, `web_search` | + `change_database` (SQL on static/dynamic) |
| Can change the menu | no | yes, by voice |

Python decides the role, never the AI. A caller can't talk their way into staff mode.


## 5. Files

| File | Job |
|---|---|
| `app.py` | FastAPI app. Webhook from OpenAI, accept/reject the call, sideband WebSocket, end-of-call order check |
| `ai.py` | Talks to Claude. Tool loop for `change_database`, `submit_order`, `web_search` |
| `db.py` | All SQL: `find_restaurant`, `send_sql`, `save_order` |
| `menu_and_data.py` | Reads both databases and builds the menu JSON that both AIs read |
| `instruction.md` | GPT-Live: who it is, the rules, how to take an order |
| `voicepromt.md` | GPT-Live: how the voice should sound |
| `db_degine_openai.md` | GPT-Live: how to read the menu JSON, and when to hand over to the backend |
| `Ai_instruction.md` | Claude: its role as the backend |
| `databaseDegine.md` | Claude: how the database works, with SQL examples for staff changes |
| `db_schema` | SQL to create a restaurant's two databases |

### What each AI reads

```mermaid
flowchart LR
    subgraph gl ["GPT-Live instructions (sent at accept)"]
        i1["instruction.md"] --> i2["voicepromt.md"] --> i3["db_degine_openai.md"] --> i4["THIS CALL: role"] --> i5["menu JSON"]
    end
    subgraph cl ["Claude system prompt (cached)"]
        c1["Ai_instruction.md"] --> c2["databaseDegine.md"] --> c3["menu JSON"]
    end
```

The parts that never change come first and the menu comes last, so the start stays the
same between calls and can be cached.


## 6. Secrets and settings (`.env`, never committed)

| Name | For |
|---|---|
| `OPENAI_API_KEY` | GPT-Live: accept, sideband |
| `OPENAI_WEBHOOK_SECRET` | checking that a webhook really comes from OpenAI |
| `AI_API_KEY` | Claude |
| `DB_HOST`, `DB_USER`, `DB_PASS` | MySQL |
