// The program: its own init, title (fire on port 2), play loop, level data. Runs from $2000.
#import "lib.inc"
.const lives = $30
.const frames = $31
* = $2000
entry:  sei
        ldx #$ff
        txs
        lda #$37
        sta $01
        lda #0
        sta $d015
        sta $d020
        lda #6
        sta $d021
        lda #$1b
        sta $d011
        lda #$15
        sta $d018
        lda #$03
        sta $dd00
        jsr sounds
        lda #3
        sta lives
        jmp title
title:  ClearScreen(1)
        Print(4, 14, name, 12)
        Print(6, 10, credit, 19)
        Print(12, 10, press, 19)
        Print(20, 8, score, 22)
poll:   WaitFrame()
        lda $dc00
        and #$10
        bne poll
play:   ClearScreen(5)
        Print(0, 8, score, 22)
call:   jsr level
tick:   WaitFrame()
        inc frames
        lda frames
        and #$3f
        bne tick
hit:    dec lives
        beq over
        lda lives
        ora #$30
        sta $0400 + 29
        jmp tick
over:   lda #3
        sta lives
        jmp title
level:  ldx #0
draw:   lda map,x
        sta $0478,x
        lda map + $100,x
        sta $0578,x
        inx
        bne draw
        rts
sounds: ldx #$18
        lda #0
quiet:  sta $d400,x
        dex
        bpl quiet
        rts
name:   .text "STONE GARDEN"
credit: .text "WRITTEN BY A AUTHOR"
press:  .text "PRESS FIRE TO START"
score:  .text "SCORE 00000    LIVES 3"
map:    .fill 512, mod(i * 7 + floor(i / 40) * 3, 11) == 0 ? $51 : $20
tables: .fill 1024, mod(i * i + 13 * i, 251)
end:
