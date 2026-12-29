// A raster chain driven by a counter: `next` installs table entry `idx` (handler and line)
// and steps `idx` through 0..2. Each entry in the counter's range is a handler with its line.
BasicUpstart2(start)
start:  sei
        lda #0
        sta idx
        jsr next
        cli
main:   jmp main
next:   ldx idx
        lda lo,x
        sta $0314
        lda hi,x
        sta $0315
        lda line,x
        sta $d012
        inx
        cpx #3
        bne ok
        ldx #0
ok:     stx idx
        rts
h1:     inc $d020
        jsr next
        asl $d019
        jmp $ea81
h2:     inc $d021
        jsr next
        asl $d019
        jmp $ea81
h3:     inc $d418
        jsr next
        asl $d019
        jmp $ea31
lo:     .byte <h1,<h2,<h3
hi:     .byte >h1,>h2,>h3
line:   .byte 50,120,250
idx:    .byte 0
