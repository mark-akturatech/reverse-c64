// probe tests: no interrupts; each pass drives keyboard column 1 and keeps row port in `row1`,
// then lets go of the columns and keeps `$DC01` in `port1` and `$DC00` in `port2`
BasicUpstart2(start)
start:  sei
        lda #$35
        sta $01
        lda #$ff
        sta $dc02
        lda #$00
        sta $dc03
loop:   lda #%11111101
        sta $dc00
        lda $dc01
        sta row1
        lda #$ff
        sta $dc00
        lda $dc01
        sta port1
        lda $dc00
        sta port2
        jmp loop
row1:   .byte 0
port1:  .byte 0
port2:  .byte 0
