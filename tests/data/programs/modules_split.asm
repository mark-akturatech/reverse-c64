// modules_split: routines for three modules side by side, a block of two routines
// copied to $C000 and run there, three routines only a patched operand names (inferred code), a
// table one module reads and one two modules read, zero-page cells per module and one shared, a
// table of handler addresses, a pointer set to a routine with #< and #>, and two absolute
// accesses to zero page
BasicUpstart2(start)
start:  ldx #0
copy:   lda payload,x
        sta $c000,x
        inx
        cpx #payload_end - payload
        bne copy
        jsr init
loop:   jsr draw
        jsr play
        jsr $c000
        jsr $c000 + (reloc_b - reloc_a)
        lda $fd
        and #1
        asl
        tax
        lda handlers,x
        sta call + 1
        lda handlers + 1,x
        sta call + 2
call:   jsr island
        jmp loop
init:   lda #0
        sta $fb
        sta.abs $fd             // an absolute store to zero page: needs its suffix
        lda $0010,y             // absolute,Y: LDA has no zero-page,Y form, so no suffix
        lda #<play
        sta $fe
        lda #>play
        sta $ff
        ldy #0
        lda ($fe),y             // (reads the first byte of play through the pointer)
        sta $fb
        rts
draw:   ldx #7
dloop:  lda screen_table,x
        sta $0400,x
        lda shared_table,x
        sta $fc
        dex
        bpl dloop
        rts
play:   ldy #3
ploop:  lda sound_table,y
        sta $d400,y
        lda shared_table,y
        sta $d404,y
        dey
        bpl ploop
        inc $fd
        rts
// only the operand the handler table patches names these three: inferred code, one object
island: jsr isl_two
        jsr isl_three
        lda $fd
        sta $fb
        rts
isl_two:
        jsr draw
        ldx $fd
        stx $0401
        rts
isl_three:
        jsr play
        ldy $fd
        sty $0402
        rts
payload:
.pseudopc $c000 {
reloc_a:
        inc $d020
        rts
reloc_b:
        inc $d021
        rts
}
payload_end:
handlers:
        .word draw, play
screen_table:
        .byte 1, 2, 3, 4, 5, 6, 7, 8
sound_table:
        .byte $10, $20, $30, $40
shared_table:
        .byte $aa, $bb, $cc, $dd, $ee, $ff, $11, $22
