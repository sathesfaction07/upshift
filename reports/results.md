# Results

**11 of 22 upgraded:** 10 by the agent, 1 by the codemod alone. Every figure comes from a clean clone with the final patch applied, in a new environment, without a network.

| Upgraded | By | Tests | After the codemod alone | Model calls | Lines |
|:--|:--|--:|--:|--:|--:|
| [hashicorp-forge/grove](https://github.com/hashicorp-forge/grove/tree/fdf8937af0c4e418972ed7e5a3caad94593e9291) | agent | 280/280 | 0/280 | 33 | +61 -181 |
| [reedylab/transcodarr](https://github.com/reedylab/transcodarr/tree/78f9dd0d249ba7380253d146d9128c17c33733ff) | agent | 148/148 | 0/148 | 33 | +19 -13 |
| [jasujm/hrefs](https://github.com/jasujm/hrefs/tree/b1153d5c598f366185ae16db5353a005c562d63d) | codemod | 69/69 | 69/69 | - | +5 -1 |
| [imjoy-team/imjoy-elfinder](https://github.com/imjoy-team/imjoy-elfinder/tree/26bc9b65eccbbf7e4e60e7ee608b2589cdb7e8a1) | agent | 49/49 | 0/49 | 16 | +7 -6 |
| [vangorra/python_withings_api](https://github.com/vangorra/python_withings_api/tree/69c21c32449b0900b4837c1299dde0611a0b8c87) | agent | 32/32 | 15/32 | 11 | +92 -74 |
| [dan-fritchman/Netlist](https://github.com/dan-fritchman/Netlist/tree/56790e83efd50725f8648f1afa3e3634d49e022d) | agent | 20/20 | 0/20 | 21 | +16 -10 |
| [iam-abbas/FastAPI-Production-Boilerplate](https://github.com/iam-abbas/FastAPI-Production-Boilerplate/tree/e6aee9a927795ac6dedda4f936f9a411b6ef86b7) | agent | 9/9 | 0/9 | 23 | +43 -43 |
| [uScheduleMe/uoapi](https://github.com/uScheduleMe/uoapi/tree/b0734570cad0ab9b52a69154dc677a095673dd27) | agent | 8/8 | 7/8 | 29 | +4 -5 |
| [BPL-Development-Team/poe-client](https://github.com/BPL-Development-Team/poe-client/tree/3b31b0dbed753dac9ef79844eb103b57b5cf865e) | agent | 7/7 | 0/7 | 40 | +165 -168 |
| [focused-dot-io/ai-custom-chatbot-data-pipeline](https://github.com/focused-dot-io/ai-custom-chatbot-data-pipeline/tree/4ab79e8491fe255d369f51a996c4cd3269aa6dd6) | agent | 5/5 | 0/5 | 19 | +3 -3 |
| [yagays/fastapi-ml-template](https://github.com/yagays/fastapi-ml-template/tree/e8f8191212e6dddd38076857283d47d05650b976) | agent | 3/3 | 0/3 | 23 | +8 -8 |

| Not upgraded | Tests | What stopped it | The agent said |
|:--|--:|:--|:--|
| [MyrikLD/photon_observer](https://github.com/MyrikLD/photon_observer/tree/f2cf159907030851c11c07d78ec9496d305dc1c0) | 21/22 | One test compares a model with a dict, which is never equal in v2. 21 of 22 pass | `test_code` |
| [nymous/pydantic-vault](https://github.com/nymous/pydantic-vault/tree/7137cea456d791baf84a9f0f134c593b0afc4ff3) | 0/43 | The tests import `BaseSettings` from pydantic, which v2 refuses | `test_code` |
| [data61/blocklib](https://github.com/data61/blocklib/tree/edfd26fbef398b48f464f68453b815ea442a5cdd) | 39/40 | One test calls `.json(indent=2)`, which v2 refuses. 39 of 40 pass | `test_code` |
| [bdd100k/bdd100k](https://github.com/bdd100k/bdd100k/tree/9ac17c6c7c51d2fc83065fccd707cd5b1882a293) | 0/46 | The tests fail inside `scalabel`, a dependency that does not work with v2 | `test_code` |
| [limx0/prefect-lakefs](https://github.com/limx0/prefect-lakefs/tree/99d7baaab16d0b185ed6438d6e4d46c28838deec) | 0/34 | Prefect 3 removed what the tests use, and Prefect 2 does not accept this package's v2 models | `test_code` |
| [alexmojaki/dryenv](https://github.com/alexmojaki/dryenv/tree/a781c8910b2fa40e9420fea5394eeba4dda22560) | 1/6 | Its version stopped reading environment variables. Some tests also read `Config`, which the library could still offer | `test_code` |
| [ourzora/offchain](https://github.com/ourzora/offchain/tree/6d966a368fb8a72be785266d561c7d4a72362c2b) | 73/79 | It loosened a text field to `Any`, so numbers are no longer turned into text. Restoring the type with `coerce_numbers_to_str` gives 78 of 79; the last test depends on timing | `test_code` |
| [basnijholt/home-assistant-streamdeck-yaml](https://github.com/basnijholt/home-assistant-streamdeck-yaml/tree/a87daa4be81c10b7c72b238fb69f90b08d0f0e17) | 0/89 | Still importing removed names after 40 model calls; it ran the tests once | nothing |
| [tlouarn/pyopenfigi](https://github.com/tlouarn/pyopenfigi/tree/d69f997a07dc168b54f83311fde4f14ff045445e) | 1/24 | `__root__` models not all converted after 40 model calls; it ran the tests once | nothing |
| [Django-Simple-API/django-simple-api](https://github.com/Django-Simple-API/django-simple-api/tree/9dd203b0899dbe3f736866702858c6e4a017a7e8) | 0/10 | Uses Pydantic's private helpers; 40 model calls, and it ran the tests once | nothing |
| [yanyongyu/JceStruct](https://github.com/yanyongyu/JceStruct/tree/3d17829db56f2b5f3f96b4a5d01d2a9b67759f51) | 0/23 | The library extends Pydantic v1's own metaclass and needs a redesign. The tests are not the obstacle | `test_code` |

| Cause | Repositories |
|:--|--:|
| The tests themselves use v1. A person has to change them | 3 |
| A dependency does not work with v2 | 2 |
| The agent's change was wrong, and it blamed the tests | 2 |
| It used up its 40 model calls | 3 |
| It gave up on a library built on Pydantic's internals | 1 |
