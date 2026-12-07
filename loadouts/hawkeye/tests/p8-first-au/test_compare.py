#!/usr/bin/env python3
"""Check P8 classifier precedence, framing and first-invalid metadata."""
import unittest

from compare import (WORD_COUNTS, classify, compare_physical, compare_upload, decode, decode_first_invalid,
                     expected_words, pinned_fixture)


def matching_words(data):
    words = {(instance, address): 0 for instance, count in WORD_COUNTS.items() for address in range(count)}
    candidate = expected_words(data)
    for instance, line_address, metadata, trailer, flags in (
        (21, 0, 0, 0x50385331, 0xC00001E7),
        (22, 0x02000000, 1 << 10, 0x50384431, 0xC0000F7D),
    ):
        for address, word in {0: 0x48454C31, 1: 0x8000003D, 2: line_address, 3: metadata, 4: 61,
                              40: trailer, 41: flags, 42: len(data)}.items():
            words[instance, address] = word
        for address, word in enumerate(candidate, 8):
            words[instance, address] = word
    for address, word in {0: 0x50385431, 1: 0xE0000000, 4: 1, 5: len(data)}.items():
        words[23, address] = word
    return words


def text_rows(words, label="P8_FIRST_AU"):
    return "\n".join(f"{label} 0 {instance} {address:02x} {word:08x}" for (instance, address), word in words.items())


def first_invalid(flags=0, offsets=0, keep=0, expected=0, metadata=0):
    return dict(zip(((21, address) for address in range(0x2C, 0x32)),
                    (0x50384631, flags, offsets, keep, expected, metadata), strict=True))


class P8ComparatorTest(unittest.TestCase):
    def setUp(self):
        self.data = pinned_fixture()
        self.words = matching_words(self.data)
        self.tag = (1, 0, 0)

    def test_exact_then_each_legacy_classification(self):
        self.assertEqual(classify(self.words, self.data, self.tag)["classification"], "both_match")
        for key, changed, expected in (
            ((23, 4), 0, "descriptor_unqualified"),
            ((21, 41), 0xA0000002, "stored_snapshot_unqualified"),
            ((22, 4), 60, "codec_snapshot_unqualified"),
            ((21, 10), self.words[21, 10] ^ 1, "stored_readback_differs"),
            ((22, 10), self.words[22, 10] ^ 1, "codec_read_differs"),
        ):
            with self.subTest(field=key):
                result = classify(self.words | {key: changed}, self.data, self.tag)
                self.assertEqual(result["classification"], expected)
                if key == (21, 41):
                    self.assertEqual(result["stored_words"], 2)
                    self.assertTrue(result["stored_invalid"])

    def test_reject_bad_trace_shape(self):
        text = text_rows(self.words)
        self.assertEqual(decode(text)[0], self.words)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            decode(text + "\n" + text.splitlines()[0])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            decode("\n".join(text.splitlines()[:-1]))

    def test_read_exact_physical_tag_and_optional_first_invalid(self):
        write = first_invalid(0xC8000002, 0x20, 0xF00, 0xF00, 0xDC04447F)
        transcript = "\n".join([text_rows(self.words), text_rows(write, "P8_FIRST_INVALID_RAW"),
                                "P8_FIRST_AU_EXPECTED_TAG 1 0 0", "P8_FIRST_AU_DUMP_PASS"])
        proof = compare_physical(transcript, self.data, self.tag)
        self.assertEqual(proof["first_invalid"]["observed_line_offset"], 0x20)
        self.assertEqual(proof["first_invalid"]["verify"]["request_id"], 0x7F)
        with self.assertRaisesRegex(ValueError, "capture tag"):
            compare_physical(transcript, self.data, (2, 0, 0))
        with self.assertRaisesRegex(ValueError, "incomplete first-invalid"):
            compare_physical(transcript.replace("P8_FIRST_INVALID_RAW 0 21 31", "other 0 21 31"), self.data, self.tag)

    def test_parse_first_invalid_variants(self):
        self.assertEqual(decode_first_invalid(first_invalid()), {"valid": False})
        for keep in (0xF0, 0x700):
            record = decode_first_invalid(first_invalid(0xC8000002, 0, keep, 0xF00, 0xDC04447F))
            self.assertTrue(record["order_fault"])
            self.assertEqual(record["observed_keep"], keep)
            self.assertEqual(record["expected_word_index"], 2)
            self.assertEqual(record["verify"]["tail"], 1)
        cutoff = decode_first_invalid(first_invalid(0xA00001E6, 1920 << 11, 0, 0x0F000000, 0))
        self.assertTrue(cutoff["cutoff_fault"])
        self.assertFalse(cutoff["candidate"])
        with self.assertRaisesRegex(ValueError, "stale metadata"):
            decode_first_invalid(first_invalid(0xA00001E6, 1920 << 11, 1))

    def test_upload_snapshot_has_context_without_descriptor(self):
        words = first_invalid(0xC8000002, 0, 0xf0, 0xf00, 0xdc04447f)
        transcript = "\n".join(("P8_FIRST_INVALID_UPLOAD_CONTEXT 1 0 0",
                                text_rows(words, "P8_FIRST_INVALID_UPLOAD_RAW"),
                                "P8_FIRST_INVALID_UPLOAD_PASS words=2 cursor=8 flags=0x20000002"))
        result = compare_upload(transcript, self.tag)
        self.assertEqual(result["host_completed_writes"], 2)
        self.assertEqual(result["first_invalid"]["expected_word_index"], 2)
        with self.assertRaisesRegex(ValueError, "upload context"):
            compare_upload(transcript, (2, 0, 0))
        with self.assertRaisesRegex(ValueError, "cursor"):
            compare_upload(transcript.replace("cursor=8", "cursor=12"), self.tag)
        with self.assertRaisesRegex(ValueError, "incomplete first-invalid"):
            compare_upload(transcript.replace("P8_FIRST_INVALID_UPLOAD_RAW 0 21 31", "other 0 21 31"), self.tag)


if __name__ == "__main__":
    unittest.main()
