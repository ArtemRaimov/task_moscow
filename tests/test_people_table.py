from __future__ import annotations
import io
import unittest
from pathlib import Path
from unittest import mock
import people_table

class FakeResponse(io.BytesIO):
    def __init__(self, payload: bytes, charset: str | None = None):
        super().__init__(payload)
        self.headers = FakeHeaders(charset)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

class FakeHeaders:
    def __init__(self, charset: str | None):
        self._charset = charset

    def get_content_charset(self):
        return self._charset

class PeopleTableTests(unittest.TestCase):
    def test_normalize_date_swaps_month_and_day(self):
        self.assertEqual(
            people_table.normalize_date("2026-15-03"),
            "2026-03-15 00:00:00",
        )

    def test_parse_person_line_handles_broken_delimiters(self):
        person = people_table.parse_person_line(
            "Сидоров Петр Андреевич\t53   улица Пушкина, 26, Екатеринбург\t2022-11-24 17:07:20"
        )
        self.assertIsNotNone(person)
        self.assertEqual(person.full_name, "Сидоров Петр Андреевич")
        self.assertEqual(person.age, "53")
        self.assertEqual(person.address, "улица Пушкина, 26, Екатеринбург")
        self.assertEqual(person.birth_date, "2022-11-24 17:07:20")

    def test_parse_person_line_handles_spaces_before_date(self):
        person = people_table.parse_person_line(
            "Иванов Иван Иванович\t41\tулица Арбат, 24, Новосибирск    1993-12-14 05:44:30"
        )
        self.assertEqual(person.age, "41")
        self.assertEqual(person.address, "улица Арбат, 24, Новосибирск")
        self.assertEqual(person.birth_date, "1993-12-14 05:44:30")

    def test_parse_person_line_repairs_mojibake(self):
        broken = (
            "РЎРѕРєРѕР»РѕРІ РђРЅРґСЂРµР№ РќРёРєРѕР»Р°РµРІРёС‡\t36\t"
            "СѓР»РёС†Р° РЎРѕРІРµС‚СЃРєР°СЏ, 63, РЎР°РЅРєС‚-РџРµС‚РµСЂР±СѓСЂРі\t"
            "2022-12-23 05:56:06"
        )
        person = people_table.parse_person_line(broken)
        self.assertEqual(
            person.full_name,
            "\u0421\u043e\u043a\u043e\u043b\u043e\u0432 "
            "\u0410\u043d\u0434\u0440\u0435\u0439 "
            "\u041d\u0438\u043a\u043e\u043b\u0430\u0435\u0432\u0438\u0447",
        )
        self.assertIn(
            "\u0421\u0430\u043d\u043a\u0442-\u041f\u0435\u0442\u0435\u0440\u0431\u0443\u0440\u0433",
            person.address,
        )

    def test_iter_people_reads_cp1251_file(self):
        path = Path("test_cp1251_sample.txt")
        content = (
            "Иванов Иван Иванович\t30\tулица Ленина, 1, Москва\t2022-01-01 10:20:30\n"
        )
        try:
            path.write_bytes(content.encode("cp1251"))
            people = list(people_table.iter_people(str(path)))
        finally:
            path.unlink(missing_ok=True)

        self.assertEqual(len(people), 1)
        self.assertEqual(people[0].full_name, "Иванов Иван Иванович")
        self.assertEqual(people[0].birth_date, "2022-01-01 10:20:30")

    def test_iter_people_reads_url(self):
        payload = (
            "Иванов Иван Иванович\t30\tулица Ленина, 1, Москва\t2022-01-01T10:20:30\n"
        ).encode("utf-8")
        with mock.patch.object(
            people_table.urllib.request,
            "urlopen",
            return_value=FakeResponse(payload, charset="utf-8"),
        ):
            people = list(people_table.iter_people("https://example.com/data.txt"))

        self.assertEqual(len(people), 1)
        self.assertEqual(people[0].birth_date, "2022-01-01 10:20:30")

    def test_iter_people_splits_escaped_newlines(self):
        path = Path("test_embedded_newline.txt")
        content = (
            "Иванов Иван Иванович\t30\tулица Ленина, 1, Москва\t2022-01-01 10:20:30\\r\\n"
            "Петров Петр Петрович\t31\tулица Мира, 2, Казань\t2022-01-02 11:20:30\n"
        )
        try:
            path.write_text(content, encoding="utf-8")
            people = list(people_table.iter_people(str(path)))
        finally:
            path.unlink(missing_ok=True)

        self.assertEqual(len(people), 2)
        self.assertEqual(people[1].full_name, "Петров Петр Петрович")

    def test_render_table_respects_width(self):
        person = people_table.Person(
            full_name="Очень Длинное Имя Фамилия Отчество",
            age="44",
            address="Очень длинный адрес, который точно придется сокращать",
            birth_date="2022-01-01 10:20:30",
        )
        table = people_table.render_table([person], width=60)
        lines = table.splitlines()

        self.assertTrue(lines)
        self.assertTrue(all(len(line) == 60 for line in lines))
        self.assertIn("...", table)

if __name__ == "__main__":
    unittest.main()
