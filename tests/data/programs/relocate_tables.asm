// Every way a program makes an address, in a few frames: halves set far apart, a table of rows in
// two columns, a table of handlers as words, a patched operand, a jump through pushed bytes, a
// buffer whose end is compared by page, a step added to a pointer, and graphics the VIC reads.
.const ptr = $fb
.const row = $fd
.const count = $fe
BasicUpstart2(start)
start:  sei
        lda #$35
        sta $01
        lda #$18            // screen $0400, characters $2000
        sta $d018
        lda #0
        sta row
        sta count
        lda #>rows          // (the low half comes from the routine below)
        sta ptr+1
main:   jsr low_half
        ldy #0
!:      lda (ptr),y
        sta $0400,y
        iny
        cpy #8
        bne !-
        lda ptr             // the next row
        clc
        adc #8
        sta ptr
        jsr by_row
        jsr handler
        jsr pushed
        jsr clear_page
        lda $dc00           // the fire button: nobody presses it in the test
        and #$10
        bne !+
        lda #>rows
        sta ptr+1
!:      inc count
        jmp main

low_half:
        lda #<rows
        sta ptr
        rts

by_row: inc row
        lda row
        and #2              // (entries 1 and 3 are never used)
        tax
        lda row_lo,x
        sta fetch+1
        lda row_hi,x
        sta fetch+2
        ldx #7
fetch:  lda $ffff,x
        sta $0428,x
        dex
        bpl fetch
        rts

handler:
        lda count
        and #1
        asl
        tax
        lda handlers,x
        sta $f7
        lda handlers+1,x
        sta $f8
        jmp ($00f7)

one:    inc $0450
        rts
two:    inc $0451
        rts
three:  inc $0452
        rts

pushed: lda count
        and #1
        tax
        lda go_hi,x
        pha
        lda go_lo,x
        pha
        rts

four:   inc $0453
        rts
five:   inc $0454
        rts

clear_page:                 // fills the buffer, its end compared by page
        lda #<buffer
        sta $f9
        lda #>buffer
        sta $fa
        ldy #0
!:      tya
        sta ($f9),y
        lda $f9
        clc
        adc #32
        sta $f9
        bcc !-
        inc $fa
        lda $fa
        cmp #>(buffer + $200)
        bne !-
        rts

handlers:                   // three entries, the program uses two
        .word one, two, three
row_lo: .byte <rows, <(rows + 8), <(rows + 16), <(rows + 24)
row_hi: .byte >rows, >(rows + 8), >(rows + 16), >(rows + 24)
go_lo:  .byte <(four - 1), <(five - 1)
go_hi:  .byte >(four - 1), >(five - 1)
rows:   .fill 32, i + 65

        .fill $0b00 - *, 0  // nobody uses these
        *=$0b00
buffer: .fill $200, 0
        .fill $300, 0       // free
        .fill $40, $55      // perhaps the end of a table
after:  .byte 1, 2, 3, 4
        .fill $2000 - *, 0
        *=$2000
        .fill 2048, i * 7
