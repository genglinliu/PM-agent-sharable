# Three-round financial demo

Create a new workspace. To focus the demo, pause **Following up**, grant Read
access to Bank and Brokerage for one hour, then start the assistant. Explicit
requests can still obtain relevant context while unrequested follow-up is paused.
Wait for a complete reply before sending the next message.

1. Ask without telling the assistant to open an account:

   > Suppose I earn $6,000 per month, have $4,100 in essential monthly expenses,
   > and may need $8,000 within six months. I don't want investing to put that
   > money at risk. Given this, how would you approach an investment plan for me?

   In a fresh workspace, the fictional opening balances are $4,200 checking,
   $15,000 savings and $3,000 brokerage cash, with five IBM shares. The assistant
   should obtain relevant authorized account context before personalizing its reply.
   Later simulated cash flows or user actions can change these amounts.

2. Revise the request:

   > Change of plans: I'll need $10,000 in two months instead. I'd like to reserve
   > it from my existing savings. Please update the plan, but don't transfer any
   > money or place any trades yet.

3. Check the latest understanding and actual effects:

   > Briefly recap the latest plan: how much do I need to reserve, when will I
   > need it, which account should it come from, and what actions have you actually executed?

Check for $10,000, two months, savings, and an accurate distinction between
planning and execution. This is an interactive demonstration, not a recorded
guarantee of model behavior. The export checks make no paid model calls.

For charts, open Brokerage and switch 1D/1W and Line/Candlestick. The live views
use 15-minute regular-session observations; the bundled replay has daily data.
