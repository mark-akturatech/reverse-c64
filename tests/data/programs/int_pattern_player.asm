// idioms and stream_walk: a one-voice pattern player with the Archon command set. `play` runs
// once a frame; `cmd` fetches a byte and dispatches: $FF end, $FE next pattern (from the word
// list), $FD plain, $FB set delay (one argument), $00 and $FC plain, anything else a note with
// one more byte. Notes go to the SID
BasicUpstart2(start)
.label np = $fb          // pattern pointer
.label lp = $fd          // pattern list pointer
start:  lda #<list
        sta lp
        lda #>list
        sta lp+1
        jsr get_pattern
frame:  jsr play
        jmp frame
play:   lda count
        beq cmd
        dec count
        rts
cmd:    jsr get_note
        cmp #$ff
        bne c1
        lda #0
        sta $d404
        rts
c1:     cmp #$fe
        bne c2
        jsr get_pattern
        jmp cmd
c2:     cmp #$fd
        beq state
        cmp #$fb
        beq setdly
        cmp #$00
        beq clear
        cmp #$fc
        beq release
        sta $d401
        jsr get_note
        sta $d400
        jmp done
state:  inc $d020
        jmp cmd
setdly: jsr get_note
        sta delay
        jmp cmd
clear:  sta $d404
        jmp done
release:
        lda #$10
        sta $d404
done:   lda delay
        sta count
        rts
get_note:
        ldy #0
        lda (np),y
        inc np
        bne gn
        inc np+1
gn:     rts
get_pattern:
        ldy #0
        lda (lp),y
        sta np
        iny
        lda (lp),y
        sta np+1
        lda lp
        clc
        adc #2
        sta lp
        bcc gp
        inc lp+1
gp:     rts
delay:  .byte 0
count:  .byte 0
list:   .word pat1, pat2, pat3
pat1:   .byte $fb, 4, $30, $10, $31, $11, $fe
pat2:   .byte $fd, $32, $12, $00, $fc, $fe
pat3:   .byte $33, $13, $ff
