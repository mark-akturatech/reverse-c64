// program_digest: input devices and KERNAL calls. `keys` selects keyboard rows $FE and $7F
// through $DC00 and reads $DC01 after each; `joy` reads $DC00 and masks bits 0-4; `paddle`
// reads $D419; `hello` prints `greeting` through CHROUT (two sites) and `bye` prints `farewell`
// (one site); `wait` calls GETIN until a key comes
BasicUpstart2(start)
start:  jsr hello
        jsr bye
loop:   jsr keys
        jsr joy
        jsr paddle
        jsr wait
        jmp loop
keys:   lda #$fe
        sta $dc00
        lda $dc01
        sta row0
        lda #$7f
        sta $dc00
        lda $dc01
        sta row7
        lda #$ff
        sta $dc00
        rts
joy:    lda $dc00
        and #$1f
        sta stick
        rts
paddle: lda $d419
        sta pot
        rts
hello:  ldx #0
!:      lda greeting,x
        beq !+
        jsr $ffd2
        inx
        bne !-
!:      lda #13
        jsr $ffd2
        rts
bye:    ldx #0
!:      lda farewell,x
        beq !+
        jsr $ffd2
        inx
        bne !-
!:      rts
wait:   jsr $ffe4
        beq wait
        rts
greeting: .text "HELLO FROM THE DIGEST: A LINE LONGER THAN SIXTY-FOUR CHARACTERS, SO CUT"
        .byte 0
farewell: .text "GOODBYE"
        .byte 0
row0:   .byte 0
row7:   .byte 0
stick:  .byte 0
pot:    .byte 0
