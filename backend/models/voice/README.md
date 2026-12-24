# Voice model

`wespeaker_resnet34_lm.onnx` — WeSpeaker ResNet34-LM speaker-embedding model,
trained on VoxCeleb, from
https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM
(file `voxceleb_resnet34_LM.onnx`, unchanged).

Licence: Creative Commons Attribution 4.0 (CC BY 4.0).
Credit: the WeSpeaker project, https://github.com/wenet-e2e/wespeaker.

Used by `app/services/voice/onnx_driver.py`. Replacing it needs a new
`MODEL_ID` there, so voiceprints made with the old model are re-enrolled
rather than compared against the new one.
