from encode_decode import encode_toon, decode_toon
import json


def _demo() -> None:
	example = {
		"users": [
			{"id": 1, "name": "Alice", "role": "admin"},
			{"id": 2, "name": "Bob", "role": "user"},
		],
		"meta": {"source": "demo", "count": 2},
		"flags": [True, False, None, 3.14],
	}

	print("JSON -> TOON")
	toon = encode_toon(example)
	print(toon)

	print("\nTOON -> JSON")
	roundtrip = decode_toon(toon)
	print(json.dumps(roundtrip, ensure_ascii=False, indent=2))
	assert roundtrip == example
	print("\nroundtrip is ok")


if __name__ == "__main__":
	_demo()