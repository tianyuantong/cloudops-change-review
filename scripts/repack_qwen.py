"""Rebuild the exact local Q4_1 file used in the optional CPU extraction experiment."""

import argparse
import hashlib
import json
import struct
from pathlib import Path

import gguf
import numpy as np

SOURCE = "f2d29621aab300336ad645567ff38c42aac755513006ef4e8a579cf7ef5256d8"
VOCAB_SIZE = 151936
LAYERS = 36
ROW_BATCH = 1024


def add_tokenizer(writer: gguf.GGUFWriter, snapshot: Path) -> None:
    tokenizer = json.loads((snapshot / "tokenizer.json").read_text(encoding="utf-8"))
    config = json.loads((snapshot / "tokenizer_config.json").read_text(encoding="utf-8"))
    writer.add_tokenizer_model("gpt2")
    writer.add_tokenizer_pre("qwen2")
    vocabulary = [f"[PAD{i}]" for i in range(VOCAB_SIZE)]
    kinds = [5] * VOCAB_SIZE
    for word, index in tokenizer["model"]["vocab"].items():
        vocabulary[index] = word
        kinds[index] = 1
    for item in tokenizer["added_tokens"]:
        index = item["id"]
        vocabulary[index] = item["content"]
        kinds[index] = 3 if item["special"] else 4
    writer.add_token_list(vocabulary)
    writer.add_token_types(kinds)
    writer.add_token_merges([" ".join(parts) for parts in tokenizer["model"]["merges"]])
    writer.add_add_bos_token(False)
    writer.add_bos_token_id(151643)
    writer.add_pad_token_id(151643)
    writer.add_eos_token_id(151645)
    writer.add_chat_template(config["chat_template"])


def add_architecture(writer: gguf.GGUFWriter) -> None:
    writer.add_name("Qwen3-8B-local")
    writer.add_context_length(40960)
    writer.add_embedding_length(4096)
    writer.add_block_count(LAYERS)
    writer.add_feed_forward_length(12288)
    writer.add_head_count(32)
    writer.add_head_count_kv(8)
    writer.add_key_length(128)
    writer.add_value_length(128)
    writer.add_rope_freq_base(1e6)
    writer.add_layer_norm_rms_eps(1e-6)


def expand_bfloat16(values: np.ndarray) -> np.ndarray:
    return (values.astype(np.uint32) << 16).view(np.float32)


def pack(weights: np.ndarray, scales: np.ndarray, biases: np.ndarray) -> np.ndarray:
    """Split each 64-value group into two 32-value blocks sharing the same scale and bias."""
    blocks = np.empty((weights.shape[0], weights.shape[1] // 4, 20), dtype=np.uint8)
    for start in range(0, len(blocks), ROW_BATCH):
        rows = slice(start, start + ROW_BATCH)
        target = blocks[rows]
        for column, values in enumerate((scales, biases)):
            half = expand_bfloat16(values[rows]).astype(np.float16)
            pair = half.view(np.uint8).reshape(len(target), -1, 2)
            target[:, ::2, column * 2 : column * 2 + 2] = pair
            target[:, 1::2, column * 2 : column * 2 + 2] = pair
        # Q4_1 stores values i and i+16 in the same byte.
        packed = weights[rows].view(np.uint8).reshape(len(target), -1, 16)
        low, high = packed[:, :, :8], packed[:, :, 8:]
        target[:, :, 4::2] = (low & 15) | (high << 4)
        target[:, :, 5::2] = (low >> 4) | (high & 240)
    return blocks


def write_tensors(writer: gguf.GGUFWriter, path: Path, header: dict, offset: int) -> None:
    mapping = gguf.get_tensor_name_map(gguf.MODEL_ARCH.QWEN3, LAYERS)
    keys = [key for key in header if key.endswith(".weight")]

    def read(key: str) -> np.memmap:
        entry = header[key]
        return np.memmap(
            path,
            offset=offset + entry["data_offsets"][0],
            dtype="<u2" if entry["dtype"] == "BF16" else "<u4",
            shape=tuple(entry["shape"]),
            mode="r",
        )

    for key in keys:
        name = mapping.get_name(key, try_suffixes=(".weight",))
        if not name:
            raise ValueError(f"Unknown tensor {key}")
        shape = header[key]["shape"]
        if len(shape) == 1:
            writer.add_tensor_info(name, shape, np.float32, shape[0] * 4)
        else:
            packed_shape = (shape[0], shape[1] * 5)
            writer.add_tensor_info(
                name,
                packed_shape,
                np.uint8,
                shape[0] * shape[1] * 5,
                gguf.GGMLQuantizationType.Q4_1,
            )
    writer.write_header_to_file()
    writer.write_kv_data_to_file()
    writer.write_ti_data_to_file()
    for key in keys:
        weights = read(key)
        if weights.ndim == 1:
            writer.write_tensor_data(expand_bfloat16(weights))
        else:
            prefix = key.removesuffix(".weight")
            writer.write_tensor_data(
                pack(weights, read(prefix + ".scales"), read(prefix + ".biases"))
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output file.")
    path = args.snapshot / "model.safetensors"
    with path.open("rb") as weights:
        if hashlib.file_digest(weights, "sha256").hexdigest() != SOURCE:
            parser.error("Use the exact snapshot in the experiment notes.")
        weights.seek(0)
        size = struct.unpack("<Q", weights.read(8))[0]
        header = json.loads(weights.read(size))
    writer = gguf.GGUFWriter(str(args.output), "qwen3")
    try:
        add_architecture(writer)
        add_tokenizer(writer, args.snapshot)
        write_tensors(writer, path, header, size + 8)
    finally:
        writer.close()


if __name__ == "__main__":
    main()
