// loops: INX / CPX #n / BNE, a test at the top (CPX / BEQ out), CPY / BCC, and DEX / BNE
// with table-1, plus a JSR inside a loop to a callee that preserves X
BasicUpstart2(start)
start:
        ldx #0
up:     lda msg,x
        sta $0400,x
        inx
        cpx #12
        bne up
        ldx #0
top:    cpx #8
        beq done_top
        lda colours,x
        sta $d800,x
        inx
        jmp top
done_top:
        ldy #0
yl:     lda #1
        sta $0500,y
        iny
        cpy #5
        bcc yl
        ldx #8
down:   lda table-1,x
        sta $0600,x
        jsr keep_x
        dex
        bne down
        rts
keep_x: lda #0
        sta $d020
        rts
msg:    .text "hello world!"
colours: .byte 1,2,3,4,5,6,7,8
table:  .byte 9,8,7,6,5,4,3,2
