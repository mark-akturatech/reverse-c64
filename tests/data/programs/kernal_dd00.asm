// kernal-effects: a KERNAL LOAD drives the serial bus, so CIA 2 port A's ATN, CLK and DATA bits
// are unknown after it while its VIC bank bits keep the value set before; SETLFS and SETNAM do
// not touch the bus. The calls are in a routine, so its caller sees them through its summary.
BasicUpstart2(start)
start:  lda #$95
        sta $dd00           // VIC bank 2, serial lines released
        jsr load
back:   lda $dd00
        sta $0402
        rts
load:
        lda #8
        ldx #8
        ldy #0
        jsr $ffba           // SETLFS
        lda #1
        ldx #<name
        ldy #>name
        jsr $ffbd           // SETNAM
before: lda $dd00
        sta $0400
        lda #0
        ldx #$00
        ldy #$c0
        jsr $ffd5           // LOAD
after:  lda $dd00
        sta $0401
        rts
name:   .text "A"
