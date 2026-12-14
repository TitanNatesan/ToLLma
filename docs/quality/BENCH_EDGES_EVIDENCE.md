# N-07 Bench Edges Evidence

## (a) Environment and method

- Date: 2026-12-13T02:38–02:40Z
- Containers: `tollms-gateway-python-legacy` Up 14h healthy, `tollms-gateway-rs` Up 8h healthy
- Images: gateway-rs 8h old, legacy 15h old
- Idle `docker stats` snapshot (point-in-time, not a profile):
  - python-edge: 0.18% CPU, 100.5MiB / 4GiB
  - rust-edge: 0.00% CPU, 10.88MiB / 2GiB
- Method: N background bash workers, sequential curl each, wait barrier, `curl -m 5` loopback, 50 warm-up discarded, 200 reqs/cell, conc {1, 10, 50}, 3 passes.

## (b) Results

### Per-pass tables

| pass | service | endpoint | conc | n | mean_ms | p50_ms | p95_ms | p99_ms | max_ms | err |
|---|---|---|---|---|---|---|---|---|---|---|
| pass1 | python | /health | 1 | 200 | 3.051 | 2.882 | 4.094 | 6.119 | 8.344 | 0.0 |
| pass1 | python | /health | 10 | 200 | 14.107 | 13.353 | 23.485 | 33.625 | 35.651 | 0.0 |
| pass1 | python | /health | 50 | 200 | 217.159 | 228.488 | 285.647 | 294.849 | 300.139 | 0.0 |
| pass1 | python | /health/ready | 1 | 200 | 5.701 | 5.557 | 7.432 | 9.642 | 9.656 | 0.0 |
| pass1 | python | /health/ready | 10 | 200 | 37.653 | 35.999 | 59.337 | 69.424 | 77.869 | 0.0 |
| pass1 | python | /health/ready | 50 | 200 | 590.783 | 329.292 | 1476.853 | 1504.325 | 1519.667 | 0.0 |
| pass1 | rust | /health | 1 | 200 | 1.049 | 1.011 | 1.350 | 1.578 | 2.005 | 0.0 |
| pass1 | rust | /health | 10 | 200 | 1.943 | 1.692 | 3.251 | 4.805 | 7.843 | 0.0 |
| pass1 | rust | /health | 50 | 200 | 6.015 | 3.211 | 16.029 | 54.019 | 87.493 | 0.0 |
| pass1 | rust | /health/ready | 1 | 200 | 9.862 | 9.339 | 14.009 | 16.290 | 16.046 | 0.0 |
| pass1 | rust | /health/ready | 10 | 200 | 92.676 | 90.850 | 138.716 | 147.558 | 153.033 | 0.0 |
| pass1 | rust | /health/ready | 50 | 200 | 479.759 | 529.944 | 567.343 | 573.011 | 578.832 | 0.0 |
| pass2 | python | /health | 1 | 200 | 2.954 | 2.869 | 3.999 | 4.981 | 5.244 | 0.0 |
| pass2 | python | /health | 10 | 200 | 15.992 | 16.255 | 24.798 | 30.085 | 31.854 | 0.0 |
| pass2 | python | /health | 50 | 200 | 83.560 | 81.601 | 188.994 | 203.318 | 205.079 | 0.0 |
| pass2 | python | /health/ready | 1 | 200 | 5.735 | 5.423 | 8.089 | 9.856 | 10.676 | 0.0 |
| pass2 | python | /health/ready | 10 | 200 | 38.772 | 37.609 | 57.358 | 73.781 | 74.026 | 0.0 |
| pass2 | python | /health/ready | 50 | 200 | 377.900 | 384.056 | 536.151 | 559.709 | 572.546 | 0.0 |
| pass2 | rust | /health | 1 | 200 | 1.036 | 1.008 | 1.297 | 1.776 | 1.863 | 0.0 |
| pass2 | rust | /health | 10 | 200 | 1.824 | 1.628 | 3.219 | 3.857 | 5.266 | 0.0 |
| pass2 | rust | /health | 50 | 200 | 4.569 | 2.962 | 12.515 | 17.838 | 35.823 | 0.0 |
| pass2 | rust | /health/ready | 1 | 200 | 9.161 | 8.784 | 13.175 | 13.740 | 14.564 | 0.0 |
| pass2 | rust | /health/ready | 10 | 200 | 97.517 | 88.256 | 147.982 | 158.721 | 161.188 | 0.0 |
| pass2 | rust | /health/ready | 50 | 200 | 491.393 | 527.463 | 570.769 | 594.634 | 611.247 | 0.0 |
| pass3 | python | /health | 1 | 200 | 3.098 | 3.018 | 3.969 | 4.843 | 6.773 | 0.0 |
| pass3 | python | /health | 10 | 200 | 15.815 | 15.009 | 26.490 | 30.779 | 31.746 | 0.0 |
| pass3 | python | /health | 50 | 200 | 136.271 | 132.603 | 240.221 | 257.246 | 259.946 | 0.0 |
| pass3 | python | /health/ready | 1 | 200 | 5.436 | 5.253 | 7.389 | 8.060 | 8.761 | 0.0 |
| pass3 | python | /health/ready | 10 | 200 | 36.973 | 35.365 | 54.896 | 84.951 | 103.141 | 0.0 |
| pass3 | python | /health/ready | 50 | 200 | 378.738 | 399.761 | 453.387 | 476.927 | 484.334 | 0.0 |
| pass3 | rust | /health | 1 | 200 | 1.112 | 1.075 | 1.382 | 1.699 | 4.067 | 0.0 |
| pass3 | rust | /health | 10 | 200 | 1.675 | 1.448 | 2.994 | 4.307 | 6.322 | 0.0 |
| pass3 | rust | /health | 50 | 200 | 4.613 | 3.325 | 11.904 | 16.734 | 19.556 | 0.0 |
| pass3 | rust | /health/ready | 1 | 200 | 10.316 | 10.080 | 13.575 | 17.040 | 18.062 | 0.0 |
| pass3 | rust | /health/ready | 10 | 200 | 76.961 | 74.153 | 93.820 | 117.255 | 135.964 | 0.0 |
| pass3 | rust | /health/ready | 50 | 200 | 746.544 | 783.397 | 936.315 | 945.437 | 947.892 | 0.0 |

### Aggregate table

| service | endpoint | conc | mean | p50 | p95 | p99 | max | err |
|---|---|---|---|---|---|---|---|---|
| python | /health | 1 | 3.034 | 2.904 | 4.026 | 5.063 | 8.344 | 0.0 |
| python | /health | 10 | 15.305 | 14.964 | 25.737 | 31.746 | 35.651 | 0.0 |
| python | /health | 50 | 145.663 | 144.445 | 269.093 | 291.164 | 300.139 | 0.0 |
| python | /health/ready | 1 | 5.624 | 5.425 | 7.705 | 9.642 | 11.656 | 0.0 |
| python | /health/ready | 10 | 37.799 | 36.182 | 57.542 | 73.834 | 103.141 | 0.0 |
| python | /health/ready | 50 | 449.140 | 380.519 | 1447.008 | 1491.906 | 1519.667 | 0.0 |
| rust | /health | 1 | 1.066 | 1.037 | 1.358 | 1.754 | 4.067 | 0.0 |
| rust | /health | 10 | 1.814 | 1.609 | 3.247 | 4.407 | 7.843 | 0.0 |
| rust | /health | 50 | 5.066 | 3.217 | 13.618 | 32.426 | 87.493 | 0.0 |
| rust | /health/ready | 1 | 9.780 | 9.405 | 13.391 | 16.127 | 19.046 | 0.0 |
| rust | /health/ready | 10 | 89.051 | 83.178 | 139.952 | 155.754 | 161.188 | 0.0 |
| rust | /health/ready | 50 | 572.565 | 543.582 | 877.240 | 941.664 | 947.892 | 0.0 |

### Rust-minus-Python delta table

| endpoint | conc | d_mean | d_p50 | d_p95 |
|---|---|---|---|---|
| /health | 1 | -1.969 | -1.867 | -2.668 |
| /health | 10 | -13.491 | -13.355 | -22.490 |
| /health | 50 | -140.597 | -141.228 | -255.475 |
| /health/ready | 1 | +4.156 | +3.980 | +5.686 |
| /health/ready | 10 | +51.252 | +46.996 | +82.410 |
| /health/ready | 50 | +123.425 | +163.063 | -569.768 |

## (c) Limitations

No per-cell warm-up, no order randomization (python-before-rust fixed order, conc ascending); conc-50 variance = noisy shared host, not a ranking claim. Readiness comparison consistent with Rust ready fanning out to Valkey + 3 HTTP probes (routes.rs:216-230, join not sequence) vs Python's PG SELECTs (health/router.py:73-89); not profiled, no fix proposed. Do NOT cite the old sequential-probe cost model (audit doc line 376 is stale).

## (d) Non-goals

No provider latency, no load-to-failure, no prod implications; no superiority claim; no improvements proposed.
