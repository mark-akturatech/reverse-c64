// stream_walk: a three-voice player in the Archon shape. `init` copies a table of pattern
// starts and a table of list starts into zero page, a byte at a time; `play` picks the voice's
// fetch and next-pattern routines through two vectors; the command loop reads through them
BasicUpstart2(start)
.label np = $3d          // three pattern pointers
.label lp = $2d          // three pattern-list pointers
start:  jsr init
frame:  jsr play
        jmp frame
init:   ldy #5
i1:     lda lists,y
        sta lp,y
        lda firsts,y
        sta np,y
        dey
        bpl i1
        rts
play:   ldx #2
p1:     txa
        asl
        tay
        lda notefn,y
        sta vnote
        lda notefn+1,y
        sta vnote+1
        lda patfn,y
        sta vpat
        lda patfn+1,y
        sta vpat+1
        jsr cmd
        dex
        bpl p1
        rts
cmd:    jsr get_note
        cmp #$ff
        bne c1
        rts
c1:     cmp #$fe
        bne c2
        jsr get_pattern
        jmp cmd
c2:     cmp #$fb
        beq setdly
        sta $d401
        jsr get_note
        sta $d400
        rts
setdly: jsr get_note
        sta delay,x
        jmp cmd
get_note:
        ldy #0
        jmp (vnote)
get_pattern:
        ldy #0
        jmp (vpat)
n1:     lda (np),y
        inc np
        bne r1
        inc np+1
r1:     rts
n2:     lda (np+2),y
        inc np+2
        bne r1
        inc np+3
        rts
n3:     lda (np+4),y
        inc np+4
        bne r1
        inc np+5
        rts
g1:     lda (lp),y
        sta np
        iny
        lda (lp),y
        sta np+1
        lda lp
        clc
        adc #2
        sta lp
        bcc r2
        inc lp+1
r2:     rts
g2:     lda (lp+2),y
        sta np+2
        iny
        lda (lp+2),y
        sta np+3
        lda lp+2
        clc
        adc #2
        sta lp+2
        bcc r2
        inc lp+3
        rts
g3:     lda (lp+4),y
        sta np+4
        iny
        lda (lp+4),y
        sta np+5
        lda lp+4
        clc
        adc #2
        sta lp+4
        bcc r2
        inc lp+5
        rts
vnote:  .word 0
vpat:   .word 0
delay:  .byte 0, 0, 0
notefn: .word n1, n2, n3
patfn:  .word g1, g2, g3
firsts: .word m1, m2, m3
lists:  .word l1, l2, l3
l1:     .word m4, m5
l2:     .word m4
l3:     .word m5
m1:     .byte $fb, 4, $30, $10, $fe
m2:     .byte $31, $11, $fe
m3:     .byte $32, $12, $fe
m4:     .byte $33, $13, $fe
m5:     .byte $34, $14, $ff
