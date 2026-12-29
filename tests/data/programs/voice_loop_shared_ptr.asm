// a voice loop (X from 2 down to 0) makes Y = X * 2 (`txa`, `asl`, `tay`), loads a routine from a
// word table into `ptr` (and a SID address from the parallel table `regs`) and calls `get`, which
// jumps through `ptr`. The main line also loads `other` from `tab2` into the same `ptr` and jumps
// through it at once (set and go); `other` loads X. Pooled per pointer cell, `get` could run
// `other` and lose X, so the loop would have no counter and the table's bound would come from the
// layout at best. Per site, `get` runs only the three table routines, X survives, and the loop
// counter bounds the table: three entries.
BasicUpstart2(start)
start:  jsr play
        ldy #0
        lda tab2,y
        sta ptr
        lda tab2+1,y
        sta ptr+1
        jmp (ptr)
play:   ldx #2
loop:   txa
        asl
        tay
        lda fns,y
        sta ptr
        lda fns+1,y
        sta ptr+1
        lda regs,y
        sta $fb
        lda regs+1,y
        sta $fc
        jsr get
        dex
        bpl loop
        rts
get:    ldy #0
        jmp (ptr)
f1:     lda $0400,y
        sta ($fb),y
        rts
f2:     lda $0401,y
        sta ($fb),y
        rts
f3:     lda $0402,y
        sta ($fb),y
        rts
other:  ldx #$ff
        stx $d020
        jmp start
fns:    .word f1, f2, f3
regs:   .word $d400, $d407, $d40e
ptr:    .word 0
tab2:   .word other
