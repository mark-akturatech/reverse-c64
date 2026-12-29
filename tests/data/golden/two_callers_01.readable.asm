#importonce
// two_callers_01.prg: module program

.segment BasicStub
    BasicUpstart2(sub_080e)             // 10 SYS2062
// one zero byte, left by BasicUpstart2 (the macro goes on at the next byte)

.segment Program
sub_080e:
    lda #$36
    sta R6510
    jsr sub_0821
    lda #$35
    sta R6510
    jsr sub_0821
    lda #$37
    sta R6510
    rts
sub_0821:
    lda R6510
    sta $0400
    jsr sub_082a
    rts
sub_082a:
    lda R6510
    sta $0401
    rts
