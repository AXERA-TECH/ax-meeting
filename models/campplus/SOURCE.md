# CAM++ speaker verification model

Source: ModelScope `iic/speech_campplus_sv_zh-cn_16k-common`
License: Apache License 2.0 (see the bundled `README.md`)

Files:

- `campplus_cn_common.bin` — model weights (27 MB, not committed to Git)
- `config.yaml` — model architecture
- `configuration.json` — ModelScope pipeline configuration
- `README.md` — original model card

If `campplus_cn_common.bin` is missing, populate this directory with:

```bash
scripts/fetch-models.sh
```

The app loads this local directory first and only falls back to ModelScope
when it is absent.
