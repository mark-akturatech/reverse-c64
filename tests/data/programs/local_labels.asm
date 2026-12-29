// Labels inside routines, one case per routine (multi-labels).
BasicUpstart2(start)
*=$0810
start:
    jsr counted
    jsr nested
    jsr either
    jsr runs_on
    jsr leaves
    jsr borrows
    lda table
    sta $d020
    lda table2+3
    sta $d021
    rts

counted:                // a loop, a skip in it, the step at its end
    ldx #5
c_loop:
    lda $0700,x
    beq c_next
    cmp #7
    bne c_skip
    lda #1
c_skip:
    sta $0400,x
    inc $d020
c_next:
    dex
    bpl c_loop
    rts

nested:
    ldx #3
n_outer:
    ldy #4
n_inner:
    sta $0500,y
    dey
    bne n_inner
    dex
    bne n_outer
    rts

either:                 // an if/else: the two forward branches cross
    lda $dc00
    beq e_else
    inc $0600
    jmp e_join
e_else:
    dec $0600
e_join:
    sta $0601
    rts

runs_on:                // no rts: runs into `leaves`
    lda #2
    sta $0602
leaves:
    lda $dc01
    beq l_return
    sta $0603
l_shared:
    sta $0604
l_return:
    rts

borrows:                // branches into another routine, patches its own operand
    lda $dc01
    sta b_patch+1
b_patch:
    lda #0
    bne b_patch
    beq l_shared

table:
    .byte 1,2,3,4,5,6
table2:
    .byte 1,2,3
    .fill 40, 0
    .byte 9
