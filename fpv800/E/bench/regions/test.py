#!/usr/bin/env python3
"""Tiny synthetic regression. No captures or device operations."""
import itertools
import unittest
import numpy as np
from analyze import Exercise, Histories, Repack, RECORD, WORD


def row(g, key=False):
    return dict(generation=g, key=int(key), write_beats=17, verify_beats=17,
                prior_beats=0 if key else 17, write_replies=1)


class Regions(unittest.TestCase):
    def test_exact_history_groups(self):
        # The same history can occur at widely separated addresses. Recheck
        # every prefix by a brute-force pair comparison, including a short tail.
        seq=np.array([[1,1,1,1,1,1,1,1,1,1,1],
                      [1,1,1,1,1,1,2,3,4,1,1],
                      [1,2,3,2,1,1,2,1,1,1,2],
                      [1,2,3,2,1,1,2,1,1,1,1]],dtype=np.uint8)
        n=seq.shape[1]
        history=Histories(n)
        for j,frame in enumerate(seq):
            data=np.zeros((n,WORD),dtype=np.uint8)
            data[:,0]=frame
            data[:,-1]=frame
            history.add(data)
            result=history.report()
            different={(a,b):bool(np.any(seq[:j+1,a]!=seq[:j+1,b]))
                       for a,b in itertools.combinations(range(n),2)}
            self.assertEqual(sum(different.values()),result["distinguished_pairs"])
            for bit,counts in result["single_bit_pairs"].items():
                stride=1<<(int(bit[1:])-5)
                subset=[d for (a,b),d in different.items() if a^b==stride]
                self.assertEqual((len(subset),sum(subset)),(counts["pairs"],counts["distinguished"]))

    def test_split_and_rollover(self):
        exercise=Exercise(2*RECORD)
        data=np.zeros((2,RECORD),dtype=np.uint8)
        for j in range(4):
            data[0,17]=j
            data[1,256]=j&1
            exercise.accept("a",j,data,row((0xfffffffe+j)&0xffffffff,j==0))
        for j in range(4):
            data[0,17]=7
            data[1,256]=0
            data[0,257]=2
            exercise.accept("b",j,data,row(45+j,j==0))
        report=exercise.report()
        for slot in report["slots"]:
            self.assertEqual(slot["traffic"]["written_pictures"],4)
            self.assertEqual(slot["traffic"]["prior_read_pictures"],3)
            d=slot["within_scene_same_slot"]
            self.assertEqual(d["comparisons_per_position"],2)
            self.assertEqual(d["all_bytes"]["changes"],1)
            self.assertEqual(d["all_bytes"]["changed"],1)
            self.assertEqual(d["zero_fill"]["static"],28)
            self.assertEqual(d["uv"]["changed"],0)
            self.assertGreaterEqual(slot["over_all_selected_writes"]["varied_bytes"],2)
        paired=report["opposite_slots_same_offset"]
        self.assertEqual(paired["comparisons_per_offset"],6)
        self.assertEqual(paired["word_pairs"]["changed"],2)
        self.assertEqual(paired["record_pairs"]["changed"],2)
        self.assertEqual(paired["byte_pairs"]["all_bytes"]["changes"],6)

    def test_reject_bad_counters(self):
        data=np.zeros((2,RECORD),dtype=np.uint8)
        ex=Exercise(data.size)
        ex.accept("a",0,data,row(3,True))
        for r in (row(3),row(5),dict(row(4),prior_beats=0),dict(row(4),verify_beats=16),
                  dict(row(4),write_replies=2)):
            with self.assertRaises(ValueError):
                ex.accept("a",1,data,r)

    def test_record_order(self):
        p=Repack(64,64)
        y=np.frombuffer(p.raw,np.uint8,count=4096).reshape(64,64)
        uv=np.frombuffer(p.raw,np.uint8,offset=4096).reshape(2,32,32)
        for j in range(16):
            col=(j&1)+2*((j>>2)&1)
            line=((j>>1)&1)+2*((j>>3)&1)
            y[line*16:line*16+16,col*16:col*16+16]=np.arange(16,dtype=np.uint8)[:,None]+16*j
            uv[:,8*line:8*line+8,8*col:8*col+8]=np.array([j,128+j])[:,None,None]
        p.digest()
        for j,r in enumerate(p.records):
            self.assertEqual(r[:256].tobytes(),bytes(range(j*16,(j+1)*16))*16)
            self.assertEqual(r[256:].tobytes(),bytes([j,128+j])+bytes(14))


if __name__=="__main__":
    unittest.main()
