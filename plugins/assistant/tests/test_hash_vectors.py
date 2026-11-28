from __future__ import annotations

import json

from serafima_assistant.context import (
    canonical_list_bytes,
    canonical_list_text,
    sha256_hex,
)

VECTORS_JSON = r"""{
  "purpose": "Hash codec vectors only; no SUT imports, not a complete context validity corpus",
  "encoding": "UTF-8, no BOM or terminal LF",
  "algorithm": "json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(comma,colon), allow_nan=False)",
  "vectors": [
    {
      "id": "prepared-unicode",
      "value": [
        {
          "role": "system",
          "content": "Ты Сима.\n\nКонтекст разговора: опущенных исполнений нет."
        },
        {
          "content": "Привет, мир 🐈",
          "role": "user"
        }
      ],
      "canonical_text": "[{\"content\":\"Ты Сима.\\n\\nКонтекст разговора: опущенных исполнений нет.\",\"role\":\"system\"},{\"content\":\"Привет, мир 🐈\",\"role\":\"user\"}]",
      "utf8_hex": "5b7b22636f6e74656e74223a22d0a2d18b20d0a1d0b8d0bcd0b02e5c6e5c6ed09ad0bed0bdd182d0b5d0bad181d18220d180d0b0d0b7d0b3d0bed0b2d0bed180d0b03a20d0bed0bfd183d189d0b5d0bdd0bdd18bd18520d0b8d181d0bfd0bed0bbd0bdd0b5d0bdd0b8d0b920d0bdd0b5d1822e222c22726f6c65223a2273797374656d227d2c7b22636f6e74656e74223a22d09fd180d0b8d0b2d0b5d1822c20d0bcd0b8d18020f09f9088222c22726f6c65223a2275736572227d5d",
      "sha256": "036e4a574a998d805397ffada85fdbd5b0579933209568e652563a3d280a71a3",
      "character_count": 131,
      "byte_count": 188
    },
    {
      "id": "prepared-reordered-keys",
      "value": [
        {
          "content": "Ты Сима.\n\nКонтекст разговора: опущенных исполнений нет.",
          "role": "system"
        },
        {
          "role": "user",
          "content": "Привет, мир 🐈"
        }
      ],
      "canonical_text": "[{\"content\":\"Ты Сима.\\n\\nКонтекст разговора: опущенных исполнений нет.\",\"role\":\"system\"},{\"content\":\"Привет, мир 🐈\",\"role\":\"user\"}]",
      "utf8_hex": "5b7b22636f6e74656e74223a22d0a2d18b20d0a1d0b8d0bcd0b02e5c6e5c6ed09ad0bed0bdd182d0b5d0bad181d18220d180d0b0d0b7d0b3d0bed0b2d0bed180d0b03a20d0bed0bfd183d189d0b5d0bdd0bdd18bd18520d0b8d181d0bfd0bed0bbd0bdd0b5d0bdd0b8d0b920d0bdd0b5d1822e222c22726f6c65223a2273797374656d227d2c7b22636f6e74656e74223a22d09fd180d0b8d0b2d0b5d1822c20d0bcd0b8d18020f09f9088222c22726f6c65223a2275736572227d5d",
      "sha256": "036e4a574a998d805397ffada85fdbd5b0579933209568e652563a3d280a71a3",
      "character_count": 131,
      "byte_count": 188
    },
    {
      "id": "answered-tool-group",
      "value": [
        {
          "role": "user",
          "content": "Прочитай заметку."
        },
        {
          "role": "assistant",
          "content": null,
          "tool_calls": [
            {
              "id": "sc_c1",
              "name": "read_work_excerpt",
              "arguments": {
                "end_line": 3,
                "start_line": 1
              }
            }
          ]
        },
        {
          "role": "tool",
          "tool_call_id": "sc_c1",
          "name": "read_work_excerpt",
          "content": "{\"status\":\"ok\",\"content\":\"данные\"}"
        },
        {
          "role": "assistant",
          "content": "Ответ по источнику.",
          "tool_calls": []
        }
      ],
      "canonical_text": "[{\"content\":\"Прочитай заметку.\",\"role\":\"user\"},{\"content\":null,\"role\":\"assistant\",\"tool_calls\":[{\"arguments\":{\"end_line\":3,\"start_line\":1},\"id\":\"sc_c1\",\"name\":\"read_work_excerpt\"}]},{\"content\":\"{\\\"status\\\":\\\"ok\\\",\\\"content\\\":\\\"данные\\\"}\",\"name\":\"read_work_excerpt\",\"role\":\"tool\",\"tool_call_id\":\"sc_c1\"},{\"content\":\"Ответ по источнику.\",\"role\":\"assistant\",\"tool_calls\":[]}]",
      "utf8_hex": "5b7b22636f6e74656e74223a22d09fd180d0bed187d0b8d182d0b0d0b920d0b7d0b0d0bcd0b5d182d0bad1832e222c22726f6c65223a2275736572227d2c7b22636f6e74656e74223a6e756c6c2c22726f6c65223a22617373697374616e74222c22746f6f6c5f63616c6c73223a5b7b22617267756d656e7473223a7b22656e645f6c696e65223a332c2273746172745f6c696e65223a317d2c226964223a2273635f6331222c226e616d65223a22726561645f776f726b5f65786365727074227d5d7d2c7b22636f6e74656e74223a227b5c227374617475735c223a5c226f6b5c222c5c22636f6e74656e745c223a5c22d0b4d0b0d0bdd0bdd18bd0b55c227d222c226e616d65223a22726561645f776f726b5f65786365727074222c22726f6c65223a22746f6f6c222c22746f6f6c5f63616c6c5f6964223a2273635f6331227d2c7b22636f6e74656e74223a22d09ed182d0b2d0b5d18220d0bfd0be20d0b8d181d182d0bed187d0bdd0b8d0bad1832e222c22726f6c65223a22617373697374616e74222c22746f6f6c5f63616c6c73223a5b5d7d5d",
      "sha256": "2ff86904a367076c42c66d21f6127f6aae5e159c83762c7f6c975b309d65fb53",
      "character_count": 372,
      "byte_count": 409
    },
    {
      "id": "executed-cancelled-group",
      "value": [
        {
          "role": "user",
          "content": "Задача a1."
        },
        {
          "role": "assistant",
          "content": "Служебная отметка: ответ на этот ход отменён. Отмена не означает откат действий инструментов",
          "tool_calls": []
        }
      ],
      "canonical_text": "[{\"content\":\"Задача a1.\",\"role\":\"user\"},{\"content\":\"Служебная отметка: ответ на этот ход отменён. Отмена не означает откат действий инструментов\",\"role\":\"assistant\",\"tool_calls\":[]}]",
      "utf8_hex": "5b7b22636f6e74656e74223a22d097d0b0d0b4d0b0d187d0b02061312e222c22726f6c65223a2275736572227d2c7b22636f6e74656e74223a22d0a1d0bbd183d0b6d0b5d0b1d0bdd0b0d18f20d0bed182d0bcd0b5d182d0bad0b03a20d0bed182d0b2d0b5d18220d0bdd0b020d18dd182d0bed18220d185d0bed0b420d0bed182d0bcd0b5d0bdd191d0bd2e20d09ed182d0bcd0b5d0bdd0b020d0bdd0b520d0bed0b7d0bdd0b0d187d0b0d0b5d18220d0bed182d0bad0b0d18220d0b4d0b5d0b9d181d182d0b2d0b8d0b920d0b8d0bdd181d182d180d183d0bcd0b5d0bdd182d0bed0b2222c22726f6c65223a22617373697374616e74222c22746f6f6c5f63616c6c73223a5b5d7d5d",
      "sha256": "6d35237775e41d7f1bf222c99d14d02cde0508c6e96de37f283c1dc66a0c5385",
      "character_count": 182,
      "byte_count": 266
    }
  ]
}"""


def vector_ids() -> set[str]:
    return {
        "prepared-unicode",
        "prepared-reordered-keys",
        "answered-tool-group",
        "executed-cancelled-group",
    }


def test_all_frozen_vectors() -> None:
    vectors = json.loads(VECTORS_JSON)["vectors"]
    assert {vector["id"] for vector in vectors} == vector_ids()
    for vector in vectors:
        value = vector["value"]
        canonical = canonical_list_text(value)
        raw = canonical_list_bytes(value)
        assert canonical == vector["canonical_text"], vector["id"]
        assert raw.hex() == vector["utf8_hex"], vector["id"]
        assert sha256_hex(raw) == vector["sha256"], vector["id"]
        assert len(canonical) == vector["character_count"], vector["id"]
        assert len(raw) == vector["byte_count"], vector["id"]
