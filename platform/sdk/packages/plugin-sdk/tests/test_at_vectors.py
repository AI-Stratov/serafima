import hashlib
import json
from pathlib import Path

import pytest

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import canonical_json
from serafima_plugin_sdk import (
    INVOCATION_CONTEXT_MAX_BYTES,
    build_model_payload,
    validate_invocation_context,
    validate_model_payload,
)

AT_VECTORS_SHA256 = "ba314b662178098829de9a0552b55a283b2d07a81a4628728a91308aa66fb2af"

AT_VECTORS_JSON = r"""{
  "schema": "serafima.at-vectors/1",
  "canonicalization": {
    "encoding": "UTF-8",
    "ensure_ascii": false,
    "sort_keys": true,
    "separators": [
      ",",
      ":"
    ],
    "allow_nan": false,
    "trailing_lf": false,
    "normalization": null
  },
  "hash_vectors": [
    {
      "id": "tool_launch",
      "preimage": {
        "issuer_instance_id": "tools_report",
        "conversation_ref": {
          "provider_instance_id": "assistant_a",
          "conversation_id": "a"
        },
        "turn_id": "turn-01",
        "tool_call_id": "report_1"
      },
      "canonical": "{\"conversation_ref\":{\"conversation_id\":\"a\",\"provider_instance_id\":\"assistant_a\"},\"issuer_instance_id\":\"tools_report\",\"tool_call_id\":\"report_1\",\"turn_id\":\"turn-01\"}",
      "sha256": "2546d63fc2b1174140987a32f70da845dc4f7449dc98332e0ed8fd24572ba783"
    },
    {
      "id": "work_accept",
      "preimage": {
        "key": {
          "issuer_instance_id": "tools_report",
          "launch_id": "2546d63fc2b1174140987a32f70da845dc4f7449dc98332e0ed8fd24572ba783"
        },
        "snapshot": {
          "launch_id": "2546d63fc2b1174140987a32f70da845dc4f7449dc98332e0ed8fd24572ba783",
          "origin": null,
          "goal": "Проверить README, без изменений.",
          "context_snapshot": {
            "project_ref": null,
            "project_resource_revision": null,
            "context_text": "",
            "resource_refs": [
              {
                "uri": "repo://fixture-repo",
                "revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
              }
            ]
          },
          "result_target": null
        },
        "assistant_return": {
          "conversation_ref": {
            "provider_instance_id": "assistant_a",
            "conversation_id": "a"
          },
          "reply_to": {
            "route": "fixture",
            "destination": "owner_a"
          }
        }
      },
      "canonical": "{\"assistant_return\":{\"conversation_ref\":{\"conversation_id\":\"a\",\"provider_instance_id\":\"assistant_a\"},\"reply_to\":{\"destination\":\"owner_a\",\"route\":\"fixture\"}},\"key\":{\"issuer_instance_id\":\"tools_report\",\"launch_id\":\"2546d63fc2b1174140987a32f70da845dc4f7449dc98332e0ed8fd24572ba783\"},\"snapshot\":{\"context_snapshot\":{\"context_text\":\"\",\"project_ref\":null,\"project_resource_revision\":null,\"resource_refs\":[{\"revision\":\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\",\"uri\":\"repo://fixture-repo\"}]},\"goal\":\"Проверить README, без изменений.\",\"launch_id\":\"2546d63fc2b1174140987a32f70da845dc4f7449dc98332e0ed8fd24572ba783\",\"origin\":null,\"result_target\":null}}",
      "sha256": "cd859abb12a4d83a0aa28756c6f75dedf77556054020d59d1195fff3f6c2103c"
    },
    {
      "id": "work_accept_headless",
      "preimage": {
        "key": {
          "issuer_instance_id": "tools_report",
          "launch_id": "2546d63fc2b1174140987a32f70da845dc4f7449dc98332e0ed8fd24572ba783"
        },
        "snapshot": {
          "launch_id": "2546d63fc2b1174140987a32f70da845dc4f7449dc98332e0ed8fd24572ba783",
          "origin": null,
          "goal": "Проверить README, без изменений.",
          "context_snapshot": {
            "project_ref": null,
            "project_resource_revision": null,
            "context_text": "",
            "resource_refs": [
              {
                "uri": "repo://fixture-repo",
                "revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
              }
            ]
          },
          "result_target": null
        },
        "assistant_return": null
      },
      "canonical": "{\"assistant_return\":null,\"key\":{\"issuer_instance_id\":\"tools_report\",\"launch_id\":\"2546d63fc2b1174140987a32f70da845dc4f7449dc98332e0ed8fd24572ba783\"},\"snapshot\":{\"context_snapshot\":{\"context_text\":\"\",\"project_ref\":null,\"project_resource_revision\":null,\"resource_refs\":[{\"revision\":\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\",\"uri\":\"repo://fixture-repo\"}]},\"goal\":\"Проверить README, без изменений.\",\"launch_id\":\"2546d63fc2b1174140987a32f70da845dc4f7449dc98332e0ed8fd24572ba783\",\"origin\":null,\"result_target\":null}}",
      "sha256": "7b1f2433888971287ea593166ec50c51a0bfddbe951626f9c3a46ba9ea87afa9"
    },
    {
      "id": "event",
      "preimage": {
        "event_id": "work_ar:work_1:result_1",
        "conversation_ref": {
          "provider_instance_id": "assistant_a",
          "conversation_id": "a"
        },
        "accepted_result_ref": {
          "work_ref": {
            "provider_instance_id": "work_ar",
            "work_id": "work_1"
          },
          "result_id": "result_1",
          "sha256": "2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b"
        },
        "reply_to": {
          "route": "fixture",
          "destination": "owner_a"
        }
      },
      "canonical": "{\"accepted_result_ref\":{\"result_id\":\"result_1\",\"sha256\":\"2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b\",\"work_ref\":{\"provider_instance_id\":\"work_ar\",\"work_id\":\"work_1\"}},\"conversation_ref\":{\"conversation_id\":\"a\",\"provider_instance_id\":\"assistant_a\"},\"event_id\":\"work_ar:work_1:result_1\",\"reply_to\":{\"destination\":\"owner_a\",\"route\":\"fixture\"}}",
      "sha256": "c75e30354df61b5e062ae273bc8f47a7c516f7551aeaaf2e8aecd604aa060654"
    },
    {
      "id": "model_payload",
      "preimage": {
        "kind": "work_result",
        "accepted_result_ref": {
          "work_ref": {
            "provider_instance_id": "work_ar",
            "work_id": "work_1"
          },
          "result_id": "result_1",
          "sha256": "2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b"
        },
        "goal": "Проверить README, без изменений.",
        "excerpt_policy": "head4000_tail2000.v0",
        "text_sha256": "2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b",
        "total_chars": 28,
        "head": "Отчёт:\nПроверка 🧪 завершена.",
        "tail": "",
        "omitted_chars": 0
      },
      "canonical": "{\"accepted_result_ref\":{\"result_id\":\"result_1\",\"sha256\":\"2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b\",\"work_ref\":{\"provider_instance_id\":\"work_ar\",\"work_id\":\"work_1\"}},\"excerpt_policy\":\"head4000_tail2000.v0\",\"goal\":\"Проверить README, без изменений.\",\"head\":\"Отчёт:\\nПроверка 🧪 завершена.\",\"kind\":\"work_result\",\"omitted_chars\":0,\"tail\":\"\",\"text_sha256\":\"2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b\",\"total_chars\":28}",
      "sha256": "981bc6e2c511680ef4551a2e9e35d49979d15786c5a14ba697d2d567338a0c72"
    },
    {
      "id": "conversation_origin",
      "preimage": {
        "kind": "conversation",
        "conversation_ref": {
          "provider_instance_id": "assistant_a",
          "conversation_id": "a"
        },
        "turn_id": "turn-01",
        "reply_to": {
          "route": "fixture",
          "destination": "owner_a"
        }
      },
      "canonical": "{\"conversation_ref\":{\"conversation_id\":\"a\",\"provider_instance_id\":\"assistant_a\"},\"kind\":\"conversation\",\"reply_to\":{\"destination\":\"owner_a\",\"route\":\"fixture\"},\"turn_id\":\"turn-01\"}",
      "sha256": "5874e52e0bdee26fc83fdf54859e7236a8f58504c1c80c8d50ed96ed615edfda"
    },
    {
      "id": "user_answered_group",
      "preimage": {
        "source_kind": "user_input",
        "messages": [
          {
            "role": "user",
            "content": "Привет, Сима 🦉"
          },
          {
            "role": "assistant",
            "content": "Готово",
            "tool_calls": []
          }
        ]
      },
      "canonical": "{\"messages\":[{\"content\":\"Привет, Сима 🦉\",\"role\":\"user\"},{\"content\":\"Готово\",\"role\":\"assistant\",\"tool_calls\":[]}],\"source_kind\":\"user_input\"}",
      "sha256": "b94453fa038b8c8b20ebda72eb10a5e94234195c078b814c370d291923530633"
    },
    {
      "id": "result_answered_group",
      "preimage": {
        "source_kind": "work_result",
        "messages": [
          {
            "role": "user",
            "content": "Внешний результат работы:\n{\"accepted_result_ref\":{\"result_id\":\"result_1\",\"sha256\":\"2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b\",\"work_ref\":{\"provider_instance_id\":\"work_ar\",\"work_id\":\"work_1\"}},\"excerpt_policy\":\"head4000_tail2000.v0\",\"goal\":\"Проверить README, без изменений.\",\"head\":\"Отчёт:\\nПроверка 🧪 завершена.\",\"kind\":\"work_result\",\"omitted_chars\":0,\"tail\":\"\",\"text_sha256\":\"2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b\",\"total_chars\":28}"
          },
          {
            "role": "assistant",
            "content": "Отчёт принят",
            "tool_calls": []
          }
        ]
      },
      "canonical": "{\"messages\":[{\"content\":\"Внешний результат работы:\\n{\\\"accepted_result_ref\\\":{\\\"result_id\\\":\\\"result_1\\\",\\\"sha256\\\":\\\"2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b\\\",\\\"work_ref\\\":{\\\"provider_instance_id\\\":\\\"work_ar\\\",\\\"work_id\\\":\\\"work_1\\\"}},\\\"excerpt_policy\\\":\\\"head4000_tail2000.v0\\\",\\\"goal\\\":\\\"Проверить README, без изменений.\\\",\\\"head\\\":\\\"Отчёт:\\\\nПроверка 🧪 завершена.\\\",\\\"kind\\\":\\\"work_result\\\",\\\"omitted_chars\\\":0,\\\"tail\\\":\\\"\\\",\\\"text_sha256\\\":\\\"2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b\\\",\\\"total_chars\\\":28}\",\"role\":\"user\"},{\"content\":\"Отчёт принят\",\"role\":\"assistant\",\"tool_calls\":[]}],\"source_kind\":\"work_result\"}",
      "sha256": "4769b7e0ec6249de6fdd98893a2bf8977d7ff77bebed959317e096ae78d60527"
    },
    {
      "id": "same_carrier_user_cancelled",
      "preimage": {
        "source_kind": "user_input",
        "messages": [
          {
            "role": "user",
            "content": "Внешний результат работы:\n{\"accepted_result_ref\":{\"result_id\":\"result_1\",\"sha256\":\"2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b\",\"work_ref\":{\"provider_instance_id\":\"work_ar\",\"work_id\":\"work_1\"}},\"excerpt_policy\":\"head4000_tail2000.v0\",\"goal\":\"Проверить README, без изменений.\",\"head\":\"Отчёт:\\nПроверка 🧪 завершена.\",\"kind\":\"work_result\",\"omitted_chars\":0,\"tail\":\"\",\"text_sha256\":\"2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b\",\"total_chars\":28}"
          },
          {
            "role": "assistant",
            "content": "Служебная отметка: ответ на этот ход отменён. Отмена не означает откат действий инструментов",
            "tool_calls": []
          }
        ]
      },
      "canonical": "{\"messages\":[{\"content\":\"Внешний результат работы:\\n{\\\"accepted_result_ref\\\":{\\\"result_id\\\":\\\"result_1\\\",\\\"sha256\\\":\\\"2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b\\\",\\\"work_ref\\\":{\\\"provider_instance_id\\\":\\\"work_ar\\\",\\\"work_id\\\":\\\"work_1\\\"}},\\\"excerpt_policy\\\":\\\"head4000_tail2000.v0\\\",\\\"goal\\\":\\\"Проверить README, без изменений.\\\",\\\"head\\\":\\\"Отчёт:\\\\nПроверка 🧪 завершена.\\\",\\\"kind\\\":\\\"work_result\\\",\\\"omitted_chars\\\":0,\\\"tail\\\":\\\"\\\",\\\"text_sha256\\\":\\\"2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b\\\",\\\"total_chars\\\":28}\",\"role\":\"user\"},{\"content\":\"Служебная отметка: ответ на этот ход отменён. Отмена не означает откат действий инструментов\",\"role\":\"assistant\",\"tool_calls\":[]}],\"source_kind\":\"user_input\"}",
      "sha256": "b03340adf921952f79f67d736b6b47bf8ee7c6444bc3b84397f9284ee3d76523"
    },
    {
      "id": "same_carrier_result_cancelled",
      "preimage": {
        "source_kind": "work_result",
        "messages": [
          {
            "role": "user",
            "content": "Внешний результат работы:\n{\"accepted_result_ref\":{\"result_id\":\"result_1\",\"sha256\":\"2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b\",\"work_ref\":{\"provider_instance_id\":\"work_ar\",\"work_id\":\"work_1\"}},\"excerpt_policy\":\"head4000_tail2000.v0\",\"goal\":\"Проверить README, без изменений.\",\"head\":\"Отчёт:\\nПроверка 🧪 завершена.\",\"kind\":\"work_result\",\"omitted_chars\":0,\"tail\":\"\",\"text_sha256\":\"2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b\",\"total_chars\":28}"
          },
          {
            "role": "assistant",
            "content": "Служебная отметка: ответ на этот ход отменён. Отмена не означает откат действий инструментов",
            "tool_calls": []
          }
        ]
      },
      "canonical": "{\"messages\":[{\"content\":\"Внешний результат работы:\\n{\\\"accepted_result_ref\\\":{\\\"result_id\\\":\\\"result_1\\\",\\\"sha256\\\":\\\"2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b\\\",\\\"work_ref\\\":{\\\"provider_instance_id\\\":\\\"work_ar\\\",\\\"work_id\\\":\\\"work_1\\\"}},\\\"excerpt_policy\\\":\\\"head4000_tail2000.v0\\\",\\\"goal\\\":\\\"Проверить README, без изменений.\\\",\\\"head\\\":\\\"Отчёт:\\\\nПроверка 🧪 завершена.\\\",\\\"kind\\\":\\\"work_result\\\",\\\"omitted_chars\\\":0,\\\"tail\\\":\\\"\\\",\\\"text_sha256\\\":\\\"2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b\\\",\\\"total_chars\\\":28}\",\"role\":\"user\"},{\"content\":\"Служебная отметка: ответ на этот ход отменён. Отмена не означает откат действий инструментов\",\"role\":\"assistant\",\"tool_calls\":[]}],\"source_kind\":\"work_result\"}",
      "sha256": "27491ad2ef5be0b53c90d35af34665c875aac3cf5f77cd27d67a66111af0b3b7"
    }
  ],
  "text_vector": {
    "text": "Отчёт:\nПроверка 🧪 завершена.",
    "utf8_sha256": "2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b"
  },
  "excerpt_vectors": [
    {
      "id": "6000",
      "text_pattern": {
        "unit": "я🦉",
        "repeat": 3000,
        "suffix": ""
      },
      "accepted_result_ref": {
        "work_ref": {
          "provider_instance_id": "work_ar",
          "work_id": "work_1"
        },
        "result_id": "result_1",
        "sha256": "07691f8b8b78c64ed8103c3d9b181727ad0878b3e3eff1660a922707a1ee1aa6"
      },
      "goal": "Проверить README, без изменений.",
      "expected": {
        "total_chars": 6000,
        "head_chars": 6000,
        "tail_chars": 0,
        "omitted_chars": 0,
        "head_utf8_sha256": "07691f8b8b78c64ed8103c3d9b181727ad0878b3e3eff1660a922707a1ee1aa6",
        "tail_utf8_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "model_payload_sha256": "7f1f3ac50766cbd66d9b775472fee8fcc716c72ed679a60e9a05649c33cf107e"
      }
    },
    {
      "id": "6001",
      "text_pattern": {
        "unit": "я🦉",
        "repeat": 3000,
        "suffix": "x"
      },
      "accepted_result_ref": {
        "work_ref": {
          "provider_instance_id": "work_ar",
          "work_id": "work_1"
        },
        "result_id": "result_1",
        "sha256": "a9f1d6a14e6a7ab1bf9ec76f7000db8202d81de02b4ffd976211c0419ca55161"
      },
      "goal": "Проверить README, без изменений.",
      "expected": {
        "total_chars": 6001,
        "head_chars": 4000,
        "tail_chars": 2000,
        "omitted_chars": 1,
        "head_utf8_sha256": "ff33df0ae0232f5d59c64df7e54445e463970eb3e462743ccef6bb589a018b00",
        "tail_utf8_sha256": "ff577e5d2b2fa2bb4ec8912749b647f35ea0be7a8726ec766f187fd97960f543",
        "model_payload_sha256": "2cd0a145f369b7dad90b933ceca0887272d486877cde5a4ffc4db5f91bb3fcb8"
      }
    },
    {
      "id": "64000",
      "text_pattern": {
        "unit": "я🦉",
        "repeat": 32000,
        "suffix": ""
      },
      "accepted_result_ref": {
        "work_ref": {
          "provider_instance_id": "work_ar",
          "work_id": "work_1"
        },
        "result_id": "result_1",
        "sha256": "2feb9af36b74a93c9a3e8813bcc6cc755cc7cc5296f2c122d357cf621c91fac5"
      },
      "goal": "Проверить README, без изменений.",
      "expected": {
        "total_chars": 64000,
        "head_chars": 4000,
        "tail_chars": 2000,
        "omitted_chars": 58000,
        "head_utf8_sha256": "ff33df0ae0232f5d59c64df7e54445e463970eb3e462743ccef6bb589a018b00",
        "tail_utf8_sha256": "a95cdee13c9dbaacee918b37467ecd53eccf2af4a0c9c1dd3f33c7de192c397a",
        "model_payload_sha256": "7ca98e9d205ef38e5394f0fa78cb40fe521414a202522053eac6e49ee2cefe90"
      }
    }
  ],
  "invocation_context_vectors": [
    {
      "value_pattern": {
        "key": "v",
        "unit": "🦉",
        "repeat": 2046,
        "suffix": ""
      },
      "canonical_utf8_bytes": 8192,
      "valid": true
    },
    {
      "value_pattern": {
        "key": "v",
        "unit": "🦉",
        "repeat": 2046,
        "suffix": "x"
      },
      "canonical_utf8_bytes": 8193,
      "valid": false
    }
  ]
}
"""

AT_VECTORS = json.loads(AT_VECTORS_JSON)


def pattern_text(pattern):
    return pattern["unit"] * pattern["repeat"] + pattern["suffix"]


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize(
    "vector", AT_VECTORS["hash_vectors"], ids=lambda vector: vector["id"]
)
def test_hash_vector_matches_sdk_canonicalization(vector):
    canonical = canonical_json(vector["preimage"])
    assert canonical == vector["canonical"]
    assert sha256_hex(canonical.encode("utf-8")) == vector["sha256"]


def test_text_vector_matches_sdk_sha256():
    vector = AT_VECTORS["text_vector"]
    assert sha256_hex(vector["text"].encode("utf-8")) == vector["utf8_sha256"]


@pytest.mark.parametrize(
    "vector", AT_VECTORS["excerpt_vectors"], ids=lambda vector: vector["id"]
)
def test_excerpt_vector_matches_model_payload_builder(vector):
    text = pattern_text(vector["text_pattern"])
    ref = vector["accepted_result_ref"]
    goal = vector["goal"]
    expected = vector["expected"]
    assert sha256_hex(text.encode("utf-8")) == ref["sha256"]
    payload = build_model_payload(text, goal, ref)
    assert payload["accepted_result_ref"] == ref
    assert payload["goal"] == goal
    assert payload["excerpt_policy"] == "head4000_tail2000.v0"
    assert payload["total_chars"] == expected["total_chars"]
    assert len(payload["head"]) == expected["head_chars"]
    assert len(payload["tail"]) == expected["tail_chars"]
    assert payload["omitted_chars"] == expected["omitted_chars"]
    assert sha256_hex(payload["head"].encode("utf-8")) == expected["head_utf8_sha256"]
    assert sha256_hex(payload["tail"].encode("utf-8")) == expected["tail_utf8_sha256"]
    assert validate_model_payload(payload, "model_payload") == payload
    assert (
        sha256_hex(canonical_json(payload).encode("utf-8"))
        == expected["model_payload_sha256"]
    )


def invocation_context_id(vector):
    pattern = vector["value_pattern"]
    return f"{pattern['repeat']}{pattern['suffix']}"


@pytest.mark.parametrize(
    "vector",
    AT_VECTORS["invocation_context_vectors"],
    ids=invocation_context_id,
)
def test_invocation_context_vector_byte_boundary(vector):
    pattern = vector["value_pattern"]
    value = {pattern["key"]: pattern_text(pattern)}
    assert len(canonical_json(value).encode("utf-8")) == vector["canonical_utf8_bytes"]
    if vector["valid"]:
        assert validate_invocation_context(value, "invocation_context") == value
    else:
        with pytest.raises(ConfigError, match="invocation_context"):
            validate_invocation_context(value, "invocation_context")


def test_invocation_context_limit_constant_matches_vectors():
    assert INVOCATION_CONTEXT_MAX_BYTES == 8192


def test_vectors_file_matches_embedded_copy():
    path = Path(__file__).parent / "fixtures" / "workflow-vectors.json"
    with open(path, "rb") as handle:
        raw = handle.read()
    assert sha256_hex(raw) == AT_VECTORS_SHA256
    assert json.loads(raw.decode("utf-8")) == AT_VECTORS
