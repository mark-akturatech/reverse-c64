// run profile: the main loop draws rows 0-1 of the screen and their colour and calls `hud`,
// whose callee `digit` writes row 0 columns 30-35; a raster interrupt (the ROMs banked out,
// the vector at $FFFE) calls `sound`, which writes SID voice 1 and sprite 0's position; `one`
// and `two` share a tail that writes the border; `never` is called only when $02 holds $99;
// `spin` is a loop whose branch goes back to its own entry; `move` runs while fire is held
BasicUpstart2(start)
start:  sei
        lda #$7f                // (the KERNAL's timer interrupt off: a raster-only program)
        sta $dc0d
        lda #$35
        sta $01
        lda #<irq
        sta $fffe
        lda #>irq
        sta $ffff
        lda #1
        sta $d01a
        jsr one
        jsr two
        cli
loop:   jsr draw
        jsr hud
        ldx #3
        jsr spin
        lda $dc00
        and #$10
        bne nofire
        jsr move
nofire:        lda $02
        cmp #$99
        bne loop
        jsr never
        jmp loop
draw:   ldx #79
dl:     lda #1
        sta $0400,x
        sta $d800,x
        dex
        bpl dl
        rts
hud:    jsr digit
        rts
digit:  ldx #5
dg:     lda #$30
        sta $0400+30,x
        dex
        bpl dg
        rts
one:    lda #1
        jmp tail
two:    lda #2
tail:   sta $d020
        rts
irq:    pha
        jsr sound
        asl $d019
        pla
        rti
sound:  lda #$20
        sta $d400
        sta $d000
        sta $d001
        rts
never:  inc $d021
        rts
move:   inc $d002
        rts
spin:   dex
        bne spin
        rts
