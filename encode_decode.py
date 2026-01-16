from __future__ import annotations

import csv
import io
import json
import re
import ast
from typing import Any, Dict, List, Tuple, Optional

# принты написаны на английском потому что у меня не работает вывод русских букв :)
class TOONError(Exception):
	"""Ошибки, возникающие при разборе или кодировании TOON."""


_TABLE_HEADER_RE = re.compile(
	r"^(?P<key>[A-Za-z_][A-Za-z0-9_]*)(?:\[(?P<count>\d+)\])?\{(?P<fields>[^}]*)\}:\s*$"
)
_KEY_VALUE_RE = re.compile(r"^(?P<key>[A-Za-z_][A-Za-z0-9_]*)\s*:\s*(?P<value>.+)$")
_KEY_OPEN_RE = re.compile(r"^(?P<key>[A-Za-z_][A-Za-z0-9_]*)\s*:\s*$")


def _leading_ws_len(s: str) -> int:
	i = 0
	while i < len(s) and s[i] in (" ", "\t"):
		i += 1
	return i


def _parse_primitive(token: str) -> Any:
	"""Разбирает примитивный токен: число, булево, null или строку (в кавычках)"""
	t = token.strip()
	if t == "true":
		return True
	if t == "false":
		return False
	if t == "null":
		return None

	# числа
	try:
		if t.startswith("-") or t[0].isdigit():
			if any(c in t for c in [".", "e", "E"]):
				return float(t)
			return int(t)
	except Exception:
		pass

	# строки в кавычках: сначала пробуем JSON, затем Python literal
	if (len(t) >= 2 and ((t[0] == '"' and t[-1] == '"') or (t[0] == "'" and t[-1] == "'"))):
		try:
			return json.loads(t)
		except Exception:
			try:
				return ast.literal_eval(t)
			except Exception:
				pass

	# фолбэк: необработанная строка
	return t


def _parse_csv_row(s: str) -> List[str]:
	"""Преобразовывает строку CSV в список значений"""
	reader = csv.reader(io.StringIO(s), delimiter=",", quotechar='"')
	for row in reader:
		return row
	return []


def decode_toon(text: str) -> Dict[str, Any]:
	"""Преобразовывает текст TOON в Python-словарь

	Поддерживаемые данные:
	- Объекты через отступы: `key:` открывает блок объекта.
	- Пары ключ-значение: `key: value` (значение — примитив или JSON-литерал).
	- Таблицы для массивов объектов: `key[n]{a,b,c}:` с последующими строками CSV с отступом.
	  Необязательный `n` проверяется, если указан.
	- Комментарии, начинающиеся с `#`, и пустые строки игнорируются.

	Ограничения:
	- Корень должен быть объектом (dict).
	- Массивы примитивов или неуниформных словарей следует задавать как JSON‑литерал в той же строке.
	"""

	lines = text.splitlines()
	root: Dict[str, Any] = {}

	class Ctx:
		def __init__(self, indent_len: int, kind: str, obj: Optional[Dict[str, Any]] = None,
					 arr: Optional[List[Dict[str, Any]]] = None, headers: Optional[List[str]] = None,
					 key: Optional[str] = None, expected_count: Optional[int] = None):
			self.indent_len = indent_len
			self.kind = kind  # 'object' or 'table'
			self.obj = obj
			self.arr = arr
			self.headers = headers or []
			self.key = key
			self.expected_count = expected_count

	stack: List[Ctx] = [Ctx(indent_len=-1, kind="object", obj=root)]

	for raw in lines:
		if not raw.strip() or raw.lstrip().startswith("#"):
			continue

		indent_len = _leading_ws_len(raw)
		content = raw[indent_len:].rstrip()

		# закрываем контексты при уменьшении отступа
		while stack and stack[-1].indent_len >= indent_len:
			# при закрытии таблицы проверяем ожидаемое количество
			top = stack[-1]
			if top.kind == "table" and top.expected_count is not None:
				if len(top.arr or []) != top.expected_count:
					raise TOONError(
						f"Row count mismatch for '{top.key}': expected {top.expected_count}, got {len(top.arr or [])}"
					)
			stack.pop()

		parent = stack[-1]

		# заголовок таблицы
		m = _TABLE_HEADER_RE.match(content)
		if m:
			key = m.group("key")
			count_str = m.group("count")
			expected_count = int(count_str) if count_str is not None else None
			fields = [f.strip() for f in (m.group("fields") or "").split(",") if f.strip()]
			if not fields:
				raise TOONError(f"Empty field list in table header for '{key}'")

			if parent.kind != "object" or parent.obj is None:
				raise TOONError("Table header must be inside an object context")
			parent.obj[key] = []
			stack.append(Ctx(indent_len=indent_len, kind="table", arr=parent.obj[key], headers=fields, key=key,
							 expected_count=expected_count))
			continue

		# строка таблицы
		if parent.kind == "table" and indent_len > parent.indent_len:
			row_cells = _parse_csv_row(content)
			if len(row_cells) != len(parent.headers):
				raise TOONError(
					f"CSV column mismatch for '{parent.key}': expected {len(parent.headers)}, got {len(row_cells)}"
				)
			row_obj: Dict[str, Any] = {}
			for h, v in zip(parent.headers, row_cells):
				row_obj[h] = _parse_primitive(v)
			# ВАЖНО: добавляем в настоящий массив, а не во временный
			if parent.arr is None:
				raise TOONError("Internal error: table array context is missing")
			parent.arr.append(row_obj)
			continue

		# строка ключ-значение
		m = _KEY_VALUE_RE.match(content)
		if m:
			key = m.group("key")
			value_str = m.group("value")
			if parent.kind != "object" or parent.obj is None:
				raise TOONError("Key-value must be inside an object context")

			# если значение похоже на JSON-коллекцию, сначала пробуем json.loads
			v = None
			vs = value_str.strip()
			if vs.startswith("{") or vs.startswith("["):
				try:
					v = json.loads(vs)
				except Exception:
					v = _parse_primitive(vs)
			else:
				v = _parse_primitive(vs)

			parent.obj[key] = v
			continue

		# открытие объекта
		m = _KEY_OPEN_RE.match(content)
		if m:
			key = m.group("key")
			if parent.kind != "object" or parent.obj is None:
				raise TOONError("Object open must be inside an object context")
			child: Dict[str, Any] = {}
			parent.obj[key] = child
			# дочерние строки должны иметь больший отступ
			stack.append(Ctx(indent_len=indent_len, kind="object", obj=child))
			continue

		# если ничего не совпало — ошибка (за исключением корректной строки таблицы)
		raise TOONError(f"unrecognized line: '{content}'")

	# закрываем оставшиеся контексты (валидируем таблицы)
	while stack:
		top = stack.pop()
		if top.kind == "table" and top.expected_count is not None:
			if len(top.arr or []) != top.expected_count:
				raise TOONError(
					f"row count mismatch for '{top.key}': expected {top.expected_count}, got {len(top.arr or [])}"
				)

	return root


def _format_primitive(value: Any) -> str:
	if value is True:
		return "true"
	if value is False:
		return "false"
	if value is None:
		return "null"
	if isinstance(value, (int, float)):
		return str(value)
	# строки: экранируем через JSON для безопасности (экранирование, запятые, пробелы)
	return json.dumps(str(value), ensure_ascii=False)


def _is_uniform_object_array(arr: List[Any]) -> Tuple[bool, List[str]]:
	if not arr:
		return False, []
	if not all(isinstance(x, dict) for x in arr):
		return False, []
	# oпределяем порядок ключей по первому элементу; проверяем одинаковый набор ключей у всех
	first_keys = list(arr[0].keys())
	first_set = set(first_keys)
	for x in arr[1:]:
		if set(x.keys()) != first_set:
			return False, []
	return True, first_keys


def encode_toon(obj: Dict[str, Any], indent: str = "  ") -> str:
	"""Преобразовывает Python‑словарь в текст в формате TOON.

	Правила:
	- Значения-словари открывают блок `key:` и далее дочерние записи с отступом.
	- Массивы униформных словарей кодируются как таблица: `key[n]{fields}:` и строки CSV.
	- Остальные массивы (примитивы или неуниформные словари) выводятся JSON‑литералом.
	- Примитивы кодируются минимально; строки цитируются JSON для корректного экранирования.
	"""

	lines: List[str] = []

	def emit_dict(d: Dict[str, Any], base_indent: str) -> None:
		for k, v in d.items():
			if isinstance(v, dict):
				lines.append(f"{base_indent}{k}:")
				emit_dict(v, base_indent + indent)
			elif isinstance(v, list):
				is_uniform, fields = _is_uniform_object_array(v)
				if is_uniform:
					lines.append(f"{base_indent}{k}[{len(v)}]{{{','.join(fields)}}}:")
					# выводим строки
					row_indent = base_indent + indent
					# используем CSV для корректного экранирования ячеек
					sio = io.StringIO()
					writer = csv.writer(sio, delimiter=",")
					for row in v:
						sio.seek(0)
						sio.truncate(0)
						# формируем ячейки: строки — как есть; числа — str(); булевы/null — в lowercase
						normalized_cells: List[str] = []
						for f in fields:
							val = row[f]
							if isinstance(val, str):
								normalized_cells.append(val)
							elif val is True:
								normalized_cells.append("true")
							elif val is False:
								normalized_cells.append("false")
							elif val is None:
								normalized_cells.append("null")
							else:
								normalized_cells.append(str(val))
						writer.writerow(normalized_cells)
						row_text = sio.getvalue().rstrip("\n")
						lines.append(f"{row_indent}{row_text}")
				else:
					# запасной вариант: выводим JSON‑литерал
					lit = json.dumps(v, ensure_ascii=False)
					lines.append(f"{base_indent}{k}: {lit}")
			else:
				lines.append(f"{base_indent}{k}: {_format_primitive(v)}")

	emit_dict(obj, base_indent="")
	return "\n".join(lines)


def json_to_toon(json_text: str, indent: str = "  ") -> str:
	data = json.loads(json_text)
	if not isinstance(data, dict):
		raise TOONError("root JSON value must be an object for TOON encoding")
	return encode_toon(data, indent=indent)


def toon_to_json(toon_text: str) -> str:
	data = decode_toon(toon_text)
	return json.dumps(data, ensure_ascii=False, indent=2)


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