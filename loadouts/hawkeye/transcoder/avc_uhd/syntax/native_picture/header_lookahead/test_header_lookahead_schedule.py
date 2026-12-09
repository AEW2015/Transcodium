#!/usr/bin/env python3
"""Directed transaction model for the native header/pixel rendezvous."""

import unittest


class JoinSchedule:
    def __init__(self, first):
        self.pixel_cursor = first
        self.epoch = 0
        self.claimed = None
        self.requested = False
        self.granted = False
        self.fault = False

    def step(self, *, claim=None, header=None, retire_pixel=False, read_ready=False,
             pixel_response=False, queue_empty=False, reconstruction_ready=False, flush=False):
        live = not (flush or self.fault)
        current = (self.epoch, self.pixel_cursor)
        claimed = self.claimed
        matched_pixel = claimed == current
        request = live and claimed is not None and not self.requested and not self.granted and read_ready
        response = live and self.requested and not self.granted and pixel_response
        header_visible = (live and self.granted and matched_pixel and queue_empty and
                          header == claimed)
        header_accepted = header_visible and reconstruction_ready
        if flush:
            self.claimed = None
            self.requested = self.granted = self.fault = False
        else:
            if live and claim is not None:
                if claimed is not None:
                    self.fault = True
                else:
                    self.claimed = claim
            if request:
                self.fault |= not matched_pixel
                self.requested |= matched_pixel
            if response:
                self.fault |= not matched_pixel
                self.granted |= matched_pixel
            if live and header is not None and (header != claimed or header[0] != self.epoch):
                self.fault = True
            if header_accepted:
                self.claimed = None
                self.requested = self.granted = False
        if retire_pixel:
            self.pixel_cursor += 1
        return request, response, header_visible, header_accepted


class HeaderLookaheadSchedule(unittest.TestCase):
    def test_header_overlaps_previous_pixel_after_row_wrap(self):
        dut = JoinSchedule(12239)
        tag = (0, 12240)
        idle = (False, False, False, False)
        self.assertEqual(dut.step(claim=tag), idle)
        for _ in range(3):
            self.assertEqual(dut.step(header=tag, reconstruction_ready=True), idle)
        self.assertEqual(dut.step(header=tag, retire_pixel=True), idle)
        self.assertEqual(dut.step(header=tag, read_ready=True), (True, False, False, False))
        self.assertEqual(dut.step(header=tag, read_ready=True), idle)
        self.assertEqual(dut.step(header=tag, pixel_response=True), (False, True, False, False))
        self.assertEqual(dut.step(header=tag, reconstruction_ready=True), idle)
        self.assertEqual(dut.step(header=tag, queue_empty=True), (False, False, True, False))
        self.assertEqual(dut.step(header=tag, queue_empty=True, reconstruction_ready=True), (False, False, True, True))
        self.assertEqual(dut.step(reconstruction_ready=True), idle)
        self.assertFalse(dut.fault)

    def test_flush_before_transfer_discards_all_visibility(self):
        dut = JoinSchedule(12000)
        tag = (0, 12000)
        dut.step(claim=tag)
        dut.step(read_ready=True)
        self.assertEqual(dut.step(header=tag, pixel_response=True, queue_empty=True,
                                  reconstruction_ready=True, flush=True), (False,) * 4)
        self.assertIsNone(dut.claimed)
        dut.epoch += 1
        self.assertEqual(dut.step(pixel_response=True, queue_empty=True, reconstruction_ready=True), (False,) * 4)
        self.assertFalse(dut.fault)

    def test_duplicate_and_wrong_address_fault_and_hide_header(self):
        dut = JoinSchedule(12000)
        tag = (0, 12000)
        dut.step(claim=tag)
        dut.step(claim=(0, 12001))
        self.assertTrue(dut.fault)
        self.assertEqual(dut.step(header=tag, read_ready=True, queue_empty=True,
                                  reconstruction_ready=True), (False,) * 4)
        dut.step(flush=True)
        dut.step(claim=(0, 12001))
        dut.step(read_ready=True)
        self.assertTrue(dut.fault)
        self.assertFalse(dut.granted)

    def test_retiring_fault_stays_failed_through_arithmetic_drain(self):
        local_fault = False
        reconstruction_idle = False
        for fault_on_pixels, arithmetic_done, old_queue_empty, expected in (
            (True, False, False, (False, True, False)),
            (False, True, True, (False, True, True)),
            (False, True, True, (True, True, True)),
        ):
            done = arithmetic_done and reconstruction_idle and old_queue_empty
            result_error = fault_on_pixels or local_fault
            reset_owners = arithmetic_done and local_fault
            self.assertEqual((done, result_error, reset_owners), expected)
            if reset_owners:
                reconstruction_idle = True
            local_fault |= fault_on_pixels


if __name__ == "__main__":
    unittest.main()
