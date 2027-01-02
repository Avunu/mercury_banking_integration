# Changelog

## [16.2.2](https://github.com/Avunu/mercury_banking_integration/compare/v16.2.1...v16.2.2) (2027-01-02)


### Bug Fixes

* **deps:** bump Avunu/site-docs/.github/workflows/check-docs.yml ([d05b11c](https://github.com/Avunu/mercury_banking_integration/commit/d05b11c543d5732b9df20a4af74fe4a520d736a9))
* **deps:** bump Avunu/site-docs/.github/workflows/check-docs.yml from 0.4.2 to 0.7.0 in the actions group ([#138](https://github.com/Avunu/mercury_banking_integration/issues/138)) ([d05b11c](https://github.com/Avunu/mercury_banking_integration/commit/d05b11c543d5732b9df20a4af74fe4a520d736a9))
* **deps:** bump https://github.com/agritheory/test_utils ([fde753e](https://github.com/Avunu/mercury_banking_integration/commit/fde753e4d18fd86480ee450b5a3fc443ed475398))
* **deps:** bump https://github.com/agritheory/test_utils from v1.31.1 to 1.31.2 in the test-utils group ([#141](https://github.com/Avunu/mercury_banking_integration/issues/141)) ([fde753e](https://github.com/Avunu/mercury_banking_integration/commit/fde753e4d18fd86480ee450b5a3fc443ed475398))

## [16.2.1](https://github.com/Avunu/mercury_banking_integration/compare/v16.2.0...v16.2.1) (2026-12-16)


### Bug Fixes

* **sync:** book transfers once, match check deposits to Payment Entries, sync credit cards ([#121](https://github.com/Avunu/mercury_banking_integration/issues/121)) ([894fb36](https://github.com/Avunu/mercury_banking_integration/commit/894fb36c9516a8224ef96004fec451d09ae2b827))

## [16.2.0](https://github.com/Avunu/mercury_banking_integration/compare/v16.1.1...v16.2.0) (2026-12-15)


### Features

* **settings:** connect to Mercury over IPv4 only ([#116](https://github.com/Avunu/mercury_banking_integration/issues/116)) ([01ecd52](https://github.com/Avunu/mercury_banking_integration/commit/01ecd5259c70580111e3f3b898d5fc2b020eb691))


### Bug Fixes

* say why the daily auto-journal sweep could not fetch a transaction ([#115](https://github.com/Avunu/mercury_banking_integration/issues/115)) ([2200b6e](https://github.com/Avunu/mercury_banking_integration/commit/2200b6e14ddcad8bd5c2b8aaf15614b87e46dad3))

## [16.1.1](https://github.com/Avunu/mercury_banking_integration/compare/v16.1.0...v16.1.1) (2026-11-21)


### Bug Fixes

* show the webhook secret in Mercury Settings and commit before verifying ([#89](https://github.com/Avunu/mercury_banking_integration/issues/89)) ([a0694fb](https://github.com/Avunu/mercury_banking_integration/commit/a0694fbd44e08d932787afa62596fb81e0da0976))

## [16.1.0](https://github.com/Avunu/mercury_banking_integration/compare/v16.0.1...v16.1.0) (2026-11-11)


### Features

* show the app's logo in the About dialog, on frappe-nix 2.4.0 ([#69](https://github.com/Avunu/mercury_banking_integration/issues/69)) ([d3d01d9](https://github.com/Avunu/mercury_banking_integration/commit/d3d01d96c852c4542682fccee97dd2c437db6374))


### Bug Fixes

* **sync:** let deadlocks fail the transfer reconcile instead of alerting ([#81](https://github.com/Avunu/mercury_banking_integration/issues/81)) ([b1d5132](https://github.com/Avunu/mercury_banking_integration/commit/b1d5132dd85640c493f8f424dcb216f39a7f1a3d))

## [16.0.1](https://github.com/Avunu/mercury_banking_integration/compare/v16.0.0...v16.0.1) (2026-10-29)


### Bug Fixes

* **payouts:** offer Pay via Mercury again for a duplicate-blocked payment ([#25](https://github.com/Avunu/mercury_banking_integration/issues/25)) ([ea9566d](https://github.com/Avunu/mercury_banking_integration/commit/ea9566df90db2bb171047e9df16c1bd47d34ae76))
* **payroll:** register the payout progress handlers once per form ([#26](https://github.com/Avunu/mercury_banking_integration/issues/26)) ([d23e606](https://github.com/Avunu/mercury_banking_integration/commit/d23e606e8dfd749e6f5ae8a4ee61023b46221e19))
* **settings:** stop Export GL Codes reporting an opened tab as blocked ([#24](https://github.com/Avunu/mercury_banking_integration/issues/24)) ([5382312](https://github.com/Avunu/mercury_banking_integration/commit/5382312b0a1420e2aba4b17559f6ef56b8a2fbc5))
* **sync:** stop parallel Mercury events from duplicating Bank Transactions ([#44](https://github.com/Avunu/mercury_banking_integration/issues/44)) ([b944b02](https://github.com/Avunu/mercury_banking_integration/commit/b944b0273106b39c62f2a0711fcb42b6d1bb0964))

## [16.0.0](https://github.com/Avunu/mercury_banking_integration/compare/v0.0.1...v16.0.0) (2026-10-20)


### Features

* auto-reconcile transfers ([9f9b0c9](https://github.com/Avunu/mercury_banking_integration/commit/9f9b0c90b058ca7a6b47247232b64c46c09f3b3d))
* automatic-reconciliation script ([2c6988b](https://github.com/Avunu/mercury_banking_integration/commit/2c6988ba2a4e1ae0c58281eee145c8ad4db6b922))
* book GL codes against any non-Asset account, party and all ([4e27d0c](https://github.com/Avunu/mercury_banking_integration/commit/4e27d0cac380aaa36a46d40681232a6cad3907a5))
* daily backfill transtranctions ([05be920](https://github.com/Avunu/mercury_banking_integration/commit/05be92021aabea8070397e7d1ab3645ea8671720))
* enhance bank account handling and syncing logic ([72fd6bd](https://github.com/Avunu/mercury_banking_integration/commit/72fd6bd5498949934ddf0e117a6c6eeeea45bbb7))
* export every non-Asset account as a GL code ([9e71147](https://github.com/Avunu/mercury_banking_integration/commit/9e711472463a67ff58c06226e610778618a51ba3))
* Initialize App ([9ecfa21](https://github.com/Avunu/mercury_banking_integration/commit/9ecfa2184adee191b189b4a48547d893e682f853))
* manual recipient link ([a594227](https://github.com/Avunu/mercury_banking_integration/commit/a5942271d04cfda67ed914b47fc217a9553b73a8))
* map GL accounts from Mercury GL Codes, not Categories ([e9bfd6b](https://github.com/Avunu/mercury_banking_integration/commit/e9bfd6b213d2873b8d11db95ab0d538f649a787a))
* match contacts with existing recipients ([8675854](https://github.com/Avunu/mercury_banking_integration/commit/86758541dd0000e22798b3b3a2390dabac8b7791))
* open Mercury's GL code mapping page after exporting the CSV ([487bf5c](https://github.com/Avunu/mercury_banking_integration/commit/487bf5ca13b0805757887ee35fbef83b35c46e47))


### Bug Fixes

* attach Mercury files via File doc instead of legacy save_file ([83ca88b](https://github.com/Avunu/mercury_banking_integration/commit/83ca88b9e7a0bdabd2f2cbe4b9518ba8e306a70c))
* don't round payroll payments ([3c92135](https://github.com/Avunu/mercury_banking_integration/commit/3c921350ccae0ba13f28b692d2d1f6dc4171530c))
* keep slip_payout_amount type-clean for a missing net_pay ([dbf5d10](https://github.com/Avunu/mercury_banking_integration/commit/dbf5d10d2c0c2e4a69e01277c36463432df5d4dd))
* never post a group cost center on an auto journal entry ([8d2e213](https://github.com/Avunu/mercury_banking_integration/commit/8d2e21320939aee08509556b0bfa7c3b1e676cda))
* update webhook status handling in health check ([b75b0e1](https://github.com/Avunu/mercury_banking_integration/commit/b75b0e12fcffdf3dc8000d9e81544412d548cd02))


### Continuous Integration

* adopt the shared CI gates ([4eef9de](https://github.com/Avunu/mercury_banking_integration/commit/4eef9de1b93e5fc7402aaf72fe652af2cb91998f))
