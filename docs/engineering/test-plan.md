# Test plan and traceability

## Strategy
| Level | What | How |
| --- | --- | --- |
| Unit | Alert rules, currency formatting, schedule matching, calibration, model metrics | `pytest` with fixed inputs |
| Integration (API) | Endpoints end to end against a temporary SQLite database, with every external service faked | FastAPI `TestClient`; no network in tests |
| Security | Headers, rate limits, body cap, signed links, webhook secret, token hashing, no enumeration | `pytest` assertions |
| Static / supply chain | Code scanning, vulnerable dependencies | CodeQL, `pip-audit`, Dependabot |
| Live verification | Each release checked on the production site after deploy | Scripted checks of version, endpoints and headers |

**Entry/exit:** every push runs the full suite; deploys happen only after it passes (NFR-16). A release is
tagged only after live verification.

## Traceability matrix

| Requirement | Test(s) in `tests/test_api.py` |
| --- | --- |
| FR-1 Place autocomplete | `test_places_and_rates` |
| FR-2 Monthly one-way fares | `test_worldwide_search_any_route`, `test_live_ingest_and_endpoints` |
| FR-3 Exact date | `test_exact_date_and_return_search` |
| FR-4 Return trips | `test_exact_date_and_return_search` |
| FR-5 Compare airlines | `test_compare_airlines_fast_refresh_and_background`, `test_airlines_known_to_fly_a_route` |
| FR-6 Real prices link to source | `test_affiliate_marker_exposed_only_when_valid` (link building), live check |
| FR-8 Any currency | `test_places_and_rates`, `test_alert_in_users_currency_end_to_end` |
| FR-9 Auto refresh | `test_compare_airlines_fast_refresh_and_background`, `test_refresh_lock_runs_once_per_interval` |
| FR-10 BUY / WAIT forecast | `test_end_to_end`, `test_model_drop_outlook_and_new_route` |
| FR-11 New-route forecasts | `test_worldwide_search_any_route`, `test_model_drop_outlook_and_new_route` |
| FR-12 Predicted drops (never empty, confidence) | `test_worldwide_search_any_route`, `test_model_drop_outlook_and_new_route`, `test_drops_panel_is_never_empty_when_there_are_live_prices` |
| FR-30 Return-trip model call | `test_return_trips_stay_combos_and_forecast` |
| FR-13 Deals | `test_live_ingest_and_endpoints` |
| FR-14 Popular this week | `test_weekly_popular_routes` |
| FR-15 Honest error metric | `test_target_sanity_and_live_error_metric` |
| FR-16 Create alert, private token | `test_alerts_double_opt_in_no_spam_and_unsubscribe` |
| FR-17 Double opt-in | `test_alerts_double_opt_in_no_spam_and_unsubscribe` |
| FR-18 Alert types | `test_alert_types_rules` |
| FR-19 Target in own currency | `test_alert_in_users_currency_end_to_end` |
| FR-20 Real prices only | `test_alerts_double_opt_in_no_spam_and_unsubscribe`, `test_alert_types_rules` |
| FR-21 Anti-spam limits | `test_alert_types_rules`, `test_alerts_double_opt_in_no_spam_and_unsubscribe` |
| FR-22 Stop / manage links | `test_alerts_double_opt_in_no_spam_and_unsubscribe`, `test_alert_in_users_currency_end_to_end` |
| FR-23 Magic link | `test_manage_alerts_magic_link` |
| FR-24 Telegram QR / email button | `test_telegram_qr_and_confirmation_email_button`, `test_telegram_connect_and_webhook_security` |
| FR-32 / FR-33 / FR-34 Stay length, exact dates, mix and match | `test_return_trips_stay_combos_and_forecast` |
| FR-35 / FR-36 Telegram paired with email, receipt, connect message | `test_telegram_paired_with_email_after_confirmation`, `test_alerts_double_opt_in_no_spam_and_unsubscribe` |
| FR-25 How it works page | `test_how_it_works_page` |
| NFR-3 Single-runner jobs | `test_refresh_lock_runs_once_per_interval` |
| NFR-4 Bounded API use | `test_worldwide_search_any_route` (repeat search not refetched) |
| NFR-7 Browser hardening | `test_security_headers_rate_limit_and_body_cap`, `test_how_it_works_page` |
| NFR-8 Input validation | `test_target_sanity_and_live_error_metric`, `test_exact_date_and_return_search`, `test_alerts_double_opt_in_no_spam_and_unsubscribe` |
| NFR-9 Hashed tokens, signed links | `test_alerts_double_opt_in_no_spam_and_unsubscribe`, `test_manage_alerts_magic_link`, `test_telegram_connect_and_webhook_security` |
| NFR-11 / NFR-12 Privacy, no enumeration | `test_manage_alerts_magic_link`, `test_alerts_double_opt_in_no_spam_and_unsubscribe` |
| NFR-17 Old data / model compatibility | `test_old_v1_model_is_replaced_on_load` |
| NFR-18 Honest accuracy | `test_target_sanity_and_live_error_metric`, `test_synthetic_is_calibrated_to_live_prices` |
| Email sender format (ADR-0004) | `test_email_sender_shows_dodofare` |
| Database URL handling (ADR-0002) | `test_db_url_normalisation` |

Requirements not covered by automated tests (FR-7 booking-site deep links, NFR-1 latency, NFR-2, NFR-6,
NFR-13–NFR-15 UI) are checked manually in a browser before each release.
