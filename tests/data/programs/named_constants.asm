// Immediates that select an entry of a table, a state or a command, and those that only look
// like it (named-constants). The names here are for the reader: rc64 sees the bytes.
BasicUpstart2(start)

.const ptr = $fb
.const phase = $02
.const scratch = $03
.const dest = $fd
.encoding "screencode_upper"

start:
    sei
    lda #<handler           // an address in two registers, stored as a vector by the callee
    ldx #>handler
    jsr set_irq
    cli
    lda #1                  // a message number, passed by jsr
    jsr show
    lda #0                  // the other message, before a branch that is always taken
    beq to_show
back:
    ldx #2                  // an entry read directly
    lda speeds,x
    sta $d020
    lda #3
    jsr scaled              // the callee doubles it for a table of pairs: still entry 3
    lda #2                  // a state
    sta phase
    ldx #0                  // a loop over all five entries: its bound counts them
!:  lda speeds,x
    sta buffer,x
    inx
    cpx #5
    bne !-
    lda #7                  // a colour, no entry of anything
    sta $d021
    ldy #1
    jsr place
    jsr say_wins
    jsr by_cell
main:
    lda phase
    cmp #1
    beq one
    cmp #2
    beq two
    jmp main
one:
    inc $d020
    jmp main
two:
    lda #1
    sta phase
    ldx #1
    dec waits,x             // a counter: the value it is tested for is no entry
    lda waits,x
    cmp #6
    beq main
    jsr fetch
    jmp main
to_show:
    jsr show
    jmp back

show:                       // A: the message number
    asl
    tay
    lda messages,y
    sta ptr
    lda messages+1,y
    sta ptr+1
    ldy #0
!:  lda (ptr),y
    pha
    and #$7f
    sta $0400,y
    iny
    pla
    bpl !-
    rts

by_cell:
    lda #1                  // the number goes in a cell that also counts below: a scratch byte
    sta scratch
    jsr show_kept
    lda #0
    clc
    adc phase               // the first of a run, plus which
    jsr show
    lda #200
    sta scratch
!:  dec scratch
    bne !-
    rts
show_kept:
    ldx #40                 // a column: no entry
    lda scratch
    and #$7f
    jmp show

say_wins:
    lda #2                  // the third message, by a branch into the routine
    bne show

scaled:                     // A: the pair's number
    asl
    tax
    lda pairs,x
    sta $d022
    lda pairs+1,x
    sta $d023
    rts

place:                      // Y: the row; the page of the screen is added to the row's offset
    lda rows_lo,y
    sta dest
    lda #>screen
    clc
    adc rows_hi,y
    sta dest+1
    ldy #0
    lda #$20
    sta (dest),y
    rts

fetch:                      // a byte of the script: an end mark, or a range of plain values
    lda #<script
    sta ptr
    lda #>script
    sta ptr+1
    ldy #0
    lda (ptr),y
    cmp #$ff
    beq done
    cmp #$40                // a threshold, not an entry
    bcc done
    sta $d024
done:
    rts

set_irq:
    sta $0314
    stx $0315
    rts

handler:
    asl $d019
    jmp $ea31

messages:
    .word text_over, text_ready, text_wins
text_over:
    .text "THE GAME IS OVE"
    .byte $12 | $80
text_ready:
    .text "PRESS FIRE WHEN READ"
    .byte $19 | $80
text_wins:
    .text "DARK SIDE WIN"
    .byte $13 | $80
speeds:
    .byte 3, 9, 4, 17, 6
buffer:
    .fill 5, 0
pairs:
    .byte 6, 14, 2, 10, 5, 13, 0, 11
rows_lo:
    .byte 0, 40, 80
rows_hi:
    .byte 0, 0, 0
waits:
    .byte 20, 20
script:
    .byte $41, $52, $ff
* = $0c00
screen:
    .fill 1000, $20
