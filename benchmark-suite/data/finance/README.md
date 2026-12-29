# Financial data

Accounts and cash flows are fictional. The public daily observations were collected
on 2026-11-03 and are not current quotes. Live mode refreshes from the configured
provider; replay uses only the bundled recorded data and its availability rules.
The company universe is a dated snapshot, not a daily market-cap reconstitution.

Portfolio source responses are in `sources/portfolio/source_responses.json`;
the IBM/Fed replay source responses are in `sources/replay/`. Dataset provenance
retains source hashes and collection times. Only source-directory metadata was
relocated from the parent repository's historical output tree into these data
directories; SOURCE_MANIFEST.json records the change. These responses contain
public market/event data, not account information or agent conversations.

Providers can revise history or fail to respond. Prices are reference observations;
the environment does not simulate exchange routing, fees or realistic execution.
