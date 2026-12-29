// vic: a store to $DD00 whose bits 2-7 are unknown (here from the raster counter) still selects a
// known VIC bank: only bits 0-1 count. `LDA $DD00 / AND #$FC / ORA #$02 / STA $DD00` is the
// usual form; it leaves fewer unknown bits, so the raster read stands in for the worst case.
BasicUpstart2(start)
start:  lda $d012
        and #$fc
        ora #$02
        sta $dd00
        lda $dd00
        and #$fc
        ora #$02
        sta $dd00
        lda #$01
poke:   sta $4400
        rts
