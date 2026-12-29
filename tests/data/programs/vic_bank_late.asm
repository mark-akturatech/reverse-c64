// vic_layout: `show` stores $D018 and is called before and after the bank changes, so its
// store is seen in both banks; the store after the change is in bank $4000 only
BasicUpstart2(start)
start:  jsr show
        lda $dd00
        and #$fc
        ora #$02
        sta $dd00
        jsr show
        lda #$1e
        sta $d018
        rts
show:   lda #$1c
        sta $d018
        rts
