// graphics-decode: shapes nothing shows, with the sprite editors' marker in byte 63 (nine in
// multicolour, one not); shapes brought to a blank area of the file before they are shown
// there; and one block that only looks like a shape
BasicUpstart2(start)
start:  sei
        ldx #0
!:      lda pics,x
        sta home,x
        inx
        cpx #192
        bne !-
        lda #$01
        sta $d015
        sta $d01c
        lda #100
        sta $d000
        sta $d001
        lda #5
        sta $d027
        lda #home/64
        sta $07f8
!:      jmp !-
        * = $2000
marked: .for (var f = 0; f < 10; f++) {
            .fill 63, mod(f * 5 + i * 7, 32)
            .byte f == 4 ? $07 : $80 + f + 1
        }
        .byte $20
        * = $2801
pics:   .fill 192, mod(i * 9, 64) + 1
        * = $3000
home:   .fill 192, 0
        .byte $60
        * = $3100
chance: .fill 63, mod(i * i * 13 + i, 256)
        .byte $0c
