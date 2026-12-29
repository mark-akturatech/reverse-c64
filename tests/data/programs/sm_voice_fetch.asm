// idioms: a loop over three voices stores each voice's fetch routine into `v`; the routine it
// calls jumps through `v`. The index is the loop counter doubled
BasicUpstart2(start)
start:  ldx #2
loop:   txa
        asl
        tay
        lda fns,y
        sta v
        lda fns+1,y
        sta v+1
        jsr fetch
        dex
        bpl loop
        rts
fetch:  jmp (v)
f0:     lda #1
        rts
f1:     lda #2
        rts
f2:     lda #3
        rts
v:      .word 0
fns:    .word f0, f1, f2
