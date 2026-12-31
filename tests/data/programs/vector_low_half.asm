// A chain of raster interrupts that lie in one page: each puts only the low half of the next one
// into $0314, through an exit they share; the high half was set once at the start. Every step of
// the chain is code the program runs. The KERNAL call goes to the ROM: the RAM below is zeros.
* = $c000
start:  sei
        jsr $ff84
        lda #<first
        sta $0314
        lda #>first
        sta $0315
        cli
loop:   lda $dc00
        and #$10
        bne loop
        lda #<second            // (the low half alone, from the main program too)
        sta $0314
        jmp loop
* = $c100
first:  lda #$10
        ldx #<first
        jmp leave
second: lda #$40
        ldx #<third
        jmp leave
third:  lda #$70
        ldx #<fourth
        jmp leave
fourth: lda #$a0
        ldx #<second
leave:  sta $d012
        stx $0314
        lda $d019
        sta $d019
        jmp $ea81
