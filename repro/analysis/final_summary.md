# Terminus Replay + Fault 全批次汇总

## Overall

- rows: 100
- replay passed: 70
- replay failed: 30
- fault input rows: 70
- actual fault injected: 69
- fault verification passed: 65
- fault passed (actual+verify): 64
- fault failed: 6
- fault injection skipped: 1

## By source batch

| source | rows | replay P/F | fault rows | actual injected | verification passed | fault P/F | skipped |
|---|---|---|---|---|---|---|---|
| 01 | 14 | 12/2 | 12 | 12 | 10 | 10/2 | 0 |
| 02 | 15 | 9/6 | 9 | 9 | 9 | 9/0 | 0 |
| 03 | 14 | 11/3 | 11 | 10 | 11 | 10/1 | 1 |
| 04 | 14 | 11/3 | 11 | 11 | 10 | 10/1 | 0 |
| 05 | 14 | 10/4 | 10 | 10 | 10 | 10/0 | 0 |
| 06 | 14 | 7/7 | 7 | 7 | 6 | 6/1 | 0 |
| 07 | 15 | 10/5 | 10 | 10 | 9 | 9/1 | 0 |

## By sub-batch

| batch | source | rows | replay P/F | fault rows | actual | verification | fault P/F | skipped |
|---|---|---|---|---|---|---|---|---|
| 01 | 01 | 14 | 12/2 | 12 | 12 | 10 | 10/2 | 0 |
| 201 | 02 | 2 | 0/2 | 0 | 0 | 0 | 0/0 | 0 |
| 202 | 02 | 2 | 2/0 | 2 | 2 | 2 | 2/0 | 0 |
| 203 | 02 | 2 | 0/2 | 0 | 0 | 0 | 0/0 | 0 |
| 204 | 02 | 1 | 1/0 | 1 | 1 | 1 | 1/0 | 0 |
| 205 | 02 | 4 | 3/1 | 3 | 3 | 3 | 3/0 | 0 |
| 206 | 02 | 4 | 3/1 | 3 | 3 | 3 | 3/0 | 0 |
| 207 | 03 | 2 | 0/2 | 0 | 0 | 0 | 0/0 | 0 |
| 208 | 03 | 6 | 5/1 | 5 | 4 | 5 | 4/1 | 1 |
| 209 | 03 | 6 | 6/0 | 6 | 6 | 6 | 6/0 | 0 |
| 210 | 04 | 2 | 2/0 | 2 | 2 | 2 | 2/0 | 0 |
| 211 | 04 | 1 | 0/1 | 0 | 0 | 0 | 0/0 | 0 |
| 212 | 04 | 7 | 5/2 | 5 | 5 | 5 | 5/0 | 0 |
| 213 | 04 | 4 | 4/0 | 4 | 4 | 3 | 3/1 | 0 |
| 214 | 05 | 1 | 1/0 | 1 | 1 | 1 | 1/0 | 0 |
| 215 | 05 | 1 | 0/1 | 0 | 0 | 0 | 0/0 | 0 |
| 216 | 05 | 1 | 0/1 | 0 | 0 | 0 | 0/0 | 0 |
| 217 | 05 | 5 | 5/0 | 5 | 5 | 5 | 5/0 | 0 |
| 218 | 05 | 6 | 4/2 | 4 | 4 | 4 | 4/0 | 0 |
| 219 | 06 | 1 | 0/1 | 0 | 0 | 0 | 0/0 | 0 |
| 220 | 06 | 1 | 1/0 | 1 | 1 | 0 | 0/1 | 0 |
| 221 | 06 | 2 | 0/2 | 0 | 0 | 0 | 0/0 | 0 |
| 222 | 06 | 1 | 1/0 | 1 | 1 | 1 | 1/0 | 0 |
| 223 | 06 | 5 | 3/2 | 3 | 3 | 3 | 3/0 | 0 |
| 224 | 06 | 4 | 2/2 | 2 | 2 | 2 | 2/0 | 0 |
| 225 | 07 | 1 | 1/0 | 1 | 1 | 0 | 0/1 | 0 |
| 226 | 07 | 1 | 0/1 | 0 | 0 | 0 | 0/0 | 0 |
| 227 | 07 | 7 | 5/2 | 5 | 5 | 5 | 5/0 | 0 |
| 228 | 07 | 6 | 4/2 | 4 | 4 | 4 | 4/0 | 0 |

## Setup failures (no replay CSV)

- batch 201 (02): hf-model-inference status=setup_failed rows_failed=2
- batch 207 (03): qemu-alpine-ssh status=setup_failed rows_failed=2
- batch 211 (04): pytorch-model-recovery status=setup_failed rows_failed=1
- batch 215 (05): qemu-startup status=setup_failed rows_failed=1
- batch 226 (07): make-mips-interpreter status=setup_failed rows_failed=1

## Replay failures

- batch 01 mailman mailman__5W9BZFV: verification=failed
- batch 01 vulnerable-secret vulnerable-secret__2yzBY8V: verification=task_failed; task_error=TimeoutError; cursor=3/6
- batch 203 mcmc-sampling-stan mcmc-sampling-stan__Ft8d9dD: verification=failed
- batch 203 mcmc-sampling-stan mcmc-sampling-stan__pqzguKq: verification=failed
- batch 205 dna-assembly dna-assembly__fnqSBnS: verification=verification_error
- batch 206 overfull-hbox overfull-hbox__RhLQrUa: verification=verification_error
- batch 208 dna-insert dna-insert__HkG6PoY: verification=verification_error
- batch 212 financial-document-processor financial-document-processor__quGQnjs: verification=failed
- batch 212 financial-document-processor financial-document-processor__Brem5fe: verification=failed
- batch 216 torch-pipeline-parallelism torch-pipeline-parallelism__NGy2mhk: verification=task_failed; task_error=TimeoutError; cursor=12/21
- batch 218 log-summary-date-ranges log-summary-date-ranges__DHkqMZU: verification=verification_error
- batch 218 log-summary-date-ranges log-summary-date-ranges__GjxMhJQ: verification=verification_error
- batch 219 build-cython-ext build-cython-ext__oQHJmRc: verification=failed
- batch 221 crack-7z-hash crack-7z-hash__cprXxMR: verification=task_failed; task_error=TimeoutError; cursor=5/15
- batch 221 crack-7z-hash crack-7z-hash__ztZDBwF: verification=task_failed; task_error=TimeoutError; cursor=2/17
- batch 223 git-multibranch git-multibranch__mxBpePj: verification=failed
- batch 223 git-multibranch git-multibranch__atrL8uo: verification=failed
- batch 224 pypi-server pypi-server__z4KsfoD: verification=failed
- batch 224 pypi-server pypi-server__2CdsxsB: verification=failed
- batch 227 break-filter-js-from-html break-filter-js-from-html__pEfFfMc: verification=failed
- batch 227 break-filter-js-from-html break-filter-js-from-html__pNSLPtX: verification=failed
- batch 228 nginx-request-logging nginx-request-logging__FUBAxQs: verification=failed
- batch 228 nginx-request-logging nginx-request-logging__CMacuNL: verification=failed

## Fault failures

- batch 01 regex-log regex-log__AEanV5S: verification=verification_error
- batch 01 regex-log regex-log__tXcS3om: verification=verification_error
- batch 208 constraints-scheduling constraints-scheduling__qymhLz4: fault_injection_skipped
- batch 213 sqlite-with-gcov sqlite-with-gcov__uxijX92: verification=failed
- batch 220 build-pov-ray build-pov-ray__oqNZo8y: verification=failed
- batch 225 build-pmars build-pmars__oUXMKkP: verification=failed
