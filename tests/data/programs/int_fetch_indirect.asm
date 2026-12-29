// idioms: `get_note` jumps through `v` to one of three fetch routines, each reading through
// its own pointer and advancing it; the loop sets `v` per voice
BasicUpstart2(start)
.label p1 = $fb
.label p2 = $fd
.label p3 = $f9
start:  ldx #2
loop:   txa
        asl
        tay
        lda fns,y
        sta v
        lda fns+1,y
        sta v+1
        jsr get_note
        sta $0400,x
        dex
        bpl loop
        rts
get_note:
        ldy #0
        jmp (v)
gn1:    lda (p1),y
        inc p1
        bne r1
        inc p1+1
r1:     rts
gn2:    lda (p2),y
        inc p2
        bne r1
        inc p2+1
        rts
gn3:    lda (p3),y
        inc p3
        bne r1
        inc p3+1
        rts
v:      .word 0
fns:    .word gn1, gn2, gn3
