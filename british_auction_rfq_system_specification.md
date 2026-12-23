# British Auction in RFQ System — Complete Project Specification

## 1. Background & Overview

### What is an RFQ?
An **RFQ (Request for Quotation)** is a procurement process where a buyer invites multiple suppliers to submit quotes for providing a service or product (such as freight/carrier transportation). Suppliers compete by offering better prices and delivery terms, and the buyer selects the most suitable quote.

### What is a British Auction (in this context)?
A **British Auction** is a competitive, open, reverse-style bidding process designed to ensure fairness and prevent last-second sniping:
- Suppliers submit bids openly and can see the current competitive standing (`L1`, `L2`, `L3`, ...).
- Suppliers can continuously lower their prices (and adjust terms) to beat competitors.
- If qualifying bidding activity occurs close to the auction end time (inside the **Trigger Window**), the auction end time is automatically extended.
- Every auction has a strict **Forced Bid Close Time**, after which bidding must stop unconditionally—no extensions may ever exceed this timestamp.

---

## 2. Problem Statement
Design and build a simplified, production-ready RFQ system that supports British Auction-style bidding, including:
- Automatic bid-time extensions based on configurable triggers.
- Strict forced close enforcement.
- Configurable auction behavior per RFQ.
- Support for **multiple distinct bids per supplier per auction** (price vs. transit-time trade-offs).
- Support for **editing previously submitted bids** with full audit history.
- Clear real-time visibility of auction progress, rankings, and extension reasons.

---

## 3. Product Goals & Success Metrics

### Product Goals & Business Objectives
- Enable transparent and fair supplier competition.
- Prevent last-minute bidding manipulation ("sniping").
- Encourage active participation from suppliers across multiple service options (e.g., Economy vs. Express).
- Help buyers achieve better final pricing and optimal delivery terms.

### Success Metrics
- Increase in the number of bids and revisions per RFQ.
- Improved final prices compared to non-extended auctions.

---

## 4. Core Functional Requirements

### 4.1 RFQ Creation
Buyers must be able to create an RFQ with the **British Auction** option enabled or disabled.

**Key Fields in RFQ Creation Form:**
- **RFQ Name / Title** (human-readable name)
- **Reference ID** (unique human-readable identifier, e.g., `RFQ-2026-0042`)
- **Bid Start Date & Time** (stored in UTC)
- **Bid Close Date & Time** (initial scheduled close time)
- **Forced Bid Close Date & Time** (absolute hard cutoff; must be later than Bid Close Time)
- **Pickup / Service Date**
- **Currency** (default: `INR`)
- **British Auction Toggle & Configuration** (X minutes, Y minutes, trigger type, optional max extensions)

### 4.2 Quote / Bid Submission (Updated Requirement: Multiple Bids per Supplier)
Suppliers must be able to submit **multiple distinct bids/quotes** for a single RFQ.

**Business Example (Carrier Transportation):**
- **Option A ("Economy 7-Day"):** Lower total price, longer transit time (7 days).
- **Option B ("Express 2-Day"):** Higher total price, shorter transit time (2 days).

**Key Fields in Quote Submission Form:**
- **Option Label** (optional human-readable label, e.g., `"Economy 7-Day"`, `"Express 2-Day"`)
- **Carrier Name**
- **Freight Charges** (`>= 0`)
- **Origin Charges** (`>= 0`)
- **Destination Charges** (`>= 0`)
- **Total Amount** (automatically calculated as `freight + origin + destination`)
- **Transit Time** (in days, `> 0`)
- **Quote Validity Date** (`quote_valid_until`)

### 4.3 Bid Editing & Withdrawal (Updated Requirement)
Suppliers must be able to **edit** any active bid they have previously submitted while the auction is `ACTIVE` (before `current_bid_close_at` and `forced_close_at`):
- Editing a bid updates the live quote immediately so rankings reflect the latest price/transit time.
- Every edit creates an **immutable revision snapshot** (version 1, 2, 3, ...) so complete audit history is never lost.
- Editing a bid can trigger an auction time extension if it occurs inside the Trigger Window and satisfies the configured trigger rule.
- Suppliers may optionally withdraw a specific bid option (`status = 'WITHDRAWN'`).

---

## 5. British Auction Configuration Options

Each British Auction RFQ has a dedicated configuration controlling when and how time extensions happen.

### 5.1 Trigger Window (`X` Minutes)
Defines how close to the `current_bid_close_at` the system monitors bidding activity.
- **Example:** If `Bid Close Time` is `6:00 PM` and `Trigger Window (X)` is `10 minutes`, the system monitors activity between `5:50 PM` and `6:00 PM`.

### 5.2 Extension Duration (`Y` Minutes)
Defines how much extra time is added when a trigger condition occurs.
- **Example:** If `Extension Duration (Y)` is `5 minutes` and a trigger fires at `5:55 PM`, `current_bid_close_at` extends from `6:00 PM` to `6:05 PM`.

### 5.3 Extension Triggers
Defines which type of activity causes the auction to extend:

| Trigger Type | Rule | Example |
| :--- | :--- | :--- |
| **`BID_RECEIVED`** (Bid/Edit in Last X Min) | Any new bid submission **or** bid edit during the trigger window extends the auction. | Trigger Window = 10 min. Bid placed/edited at 5:55 PM → extends by Y minutes. |
| **`ANY_RANK_CHANGE`** (Any Rank Change in Last X Min) | Any shift in the ranking order of active bids during the trigger window extends the auction. | Supplier B underbids Supplier A at 5:58 PM → rankings change → extends by Y minutes. |
| **`L1_RANK_CHANGE`** (Lowest Bidder Change in Last X Min) | Extends **only** when the #1 lowest-priced bid (`L1`) changes during the trigger window. | Supplier C becomes the new `L1` at 5:59 PM → extends by Y minutes. |

### 5.4 Optional Extension Cap
- `max_extensions` (nullable): Optionally limits the total number of extensions allowed before the auction closes.

---

## 6. Validation & Business Rules

1. `bid_start_at < initial_bid_close_at`
2. `forced_close_at > initial_bid_close_at` (Forced Bid Close Time must always be greater than Bid Close Time).
3. `current_bid_close_at` must always satisfy: `initial_bid_close_at <= current_bid_close_at <= forced_close_at`.
4. **Hard Cap Rule:** Auction extensions must **never** exceed `forced_close_at`:
   $$\text{new\_close\_at} = \min(\text{current\_bid\_close\_at} + Y\text{ min},\ \text{forced\_close\_at})$$
5. Bids and edits are only accepted when `status = 'ACTIVE'` and `bid_start_at <= NOW() < LEAST(current_bid_close_at, forced_close_at)`.
6. All monetary charges must be non-negative (`>= 0`) and stored with exact fixed-point decimal precision (`NUMERIC(14, 2)`).
7. `transit_time_days` must be a positive integer (`> 0`).
8. Only the owning supplier organization can edit or withdraw their bids.

---

## 7. Pages & UI Requirements

### 7.1 Auction Listing Page
Displays a list of all British Auctions with:
- **RFQ Name / Reference ID**
- **Current Lowest Bid** (`current_lowest_bid_amt`)
- **Current Bid Close Time** (`current_bid_close_at`)
- **Forced Close Time** (`forced_close_at`)
- **Auction Status** (`ACTIVE` / `SCHEDULED` / `CLOSED` / `FORCE_CLOSED`)

### 7.2 Auction Details Page
For a selected RFQ, displays:
- **All active supplier bids** (sorted by `total_amount ASC`, with optional sort by `transit_time_days ASC`).
- **Live supplier/bid ranking** (`L1`, `L2`, `L3`, ...).
- **Quote details:** option label, carrier name, freight/origin/destination charges, total amount, transit time (days), quote validity.
- **Bid edit history:** revision trail per bid option (version number, previous values, timestamp, editor).
- **Auction configuration:** Trigger Window (`X` minutes), Extension Duration (`Y` minutes), and Trigger Type.
- **Unified Activity Log:**
  - Bid submissions (`BID_SUBMITTED`)
  - Bid edits (`BID_UPDATED`) & withdrawals (`BID_WITHDRAWN`)
  - Time extensions (`TIME_EXTENDED`) with old close time, new close time, and explicit reason for each extension.