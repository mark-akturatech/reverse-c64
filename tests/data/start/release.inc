// A release's own code around a packed game: an intro with a scroller that waits for SPACE
// and, when the file importing this defines them, a question about lives (TRAINER) and an added
// page of instructions (PAGE). The game (PAYLOAD_FILE, exclusive-or $5A, for DST, started at
// ENTRY) is unpacked after the last screen by code run from $0100; "Y" changes the DEC at PATCH.
// With HOOK it also puts a routine at HOOKED and changes the JSR at CALL to go by it to LEVEL.
#import "lib.inc"
.const flag = $02
.const at = $03
.const src = $fb
.const dst = $fd
BasicUpstart2(start)
start:  sei
        lda #0
        sta flag
        sta $d020
        sta $d021
        ClearScreen(3)
        Print(3, 6, made, 27)
        Print(6, 6, title, 25)
        Print(20, 8, space, 23)
        lda #0
        sta at
        lda #<scroll
        sta $0314
        lda #>scroll
        sta $0315
        cli
wait:   lda #$7f
        sta $dc00
        lda $dc01
        and #$10
        bne wait
#if TRAINER
        sei
        lda #<$ea31
        sta $0314
        lda #>$ea31
        sta $0315
        cli
        ClearScreen(7)
        Print(8, 6, question, 27)
        lda #0
        sta $c6
ask:    jsr $ffe4
        cmp #$59
        beq yes
        cmp #$4e
        beq no
        jmp ask
yes:    inc flag
no:
#endif
#if PAGE
        ClearScreen(13)
        Print(2, 6, howto, 23)
        Print(5, 2, how1, 32)
        Print(7, 2, how2, 32)
        Print(22, 8, fire, 21)
release:
        lda $dc00
        and #$10
        beq release
more:   lda $dc00
        and #$10
        bne more
#endif
        sei
        ldx #0
move:   lda unpack,x
        sta $0100,x
        inx
        cpx #unpack_end - unpack
        bne move
        ldx #$ff
        txs
        jmp $0100
scroll: inc $d019
        ldx #0
shift:  lda $0400 + 40 * 24 + 1,x
        sta $0400 + 40 * 24,x
        inx
        cpx #39
        bne shift
        ldx at
        lda message,x
        sta $0400 + 40 * 24 + 39
        inx
        cpx #message_end - message
        bne keep
        ldx #0
keep:   stx at
        jmp $ea31
unpack:
.pseudopc $0100 {
        ldx #>LEN
        ldy #<LEN
        lda #<(payload + (LEN & $ff00))
        sta src
        lda #>(payload + (LEN & $ff00))
        sta src + 1
        lda #<(DST + (LEN & $ff00))
        sta dst
        lda #>(DST + (LEN & $ff00))
        sta dst + 1
next:   cpy #0
        bne byte
        cpx #0
        beq done
        dex
        dec src + 1
        dec dst + 1
byte:   dey
        lda (src),y
        eor #$5a
        sta (dst),y
        jmp next
done:   lda flag
        beq run
        lda #$a5        // DEC zp becomes LDA zp
        sta PATCH
run:
#if HOOK
        ldx #hook_end - hook
put:    lda hook - 1,x
        sta HOOKED - 1,x
        dex
        bne put
        lda #<HOOKED    // the call of the level drawing goes by the added routine
        sta CALL + 1
        lda #>HOOKED
        sta CALL + 2
#endif
        jmp ENTRY
}
unpack_end:
#if HOOK
hook:
.pseudopc HOOKED {
        lda $dc01       // RUN/STOP leaves the level
        and #$80
        bne draw
        inc $d020
draw:   jmp LEVEL
}
hook_end:
#endif
made:   .text "CRACKED BY THE EXAMPLE CREW"
title:  .text "STONE GARDEN PLUS TRAINER"
space:  .text "PRESS SPACE TO CONTINUE"
message:
        .text "GREETINGS TO EVERYBODY WHO READS THIS TEST MESSAGE FROM THE EXAMPLE CREW     "
message_end:
question: .text "UNLIMITED LIVES (Y OR N) ? "
howto:  .text "HOW TO PLAY BY THE CREW"
how1:   .text "MOVE THE STONES WITH JOYSTICK 2 "
how2:   .text "CLEAR THE GARDEN BEFORE NIGHT   "
fire:   .text "FIRE STARTS THE GAME "
payload: PAYLOAD_FILE()
