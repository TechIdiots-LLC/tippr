// a form sent into a frame (a file upload) gets its answer as the frame's
// page: hand it to the page that sent it (uploadedimage.html,
// validatedMultipartForm's answer and promotecontroller's S3 upload)
!function() {
  var el = document.getElementById('upload-answer');
  if (!el) {
    return;
  }
  var answer = JSON.parse(el.textContent);
  if (answer.image) {
    parent.completedUploadImage.apply(parent, answer.image);
  } else if (answer.s3) {
    // a sponsored post's image, sent to S3 (image-upload.js)
    parent.__s3_callbacks__[answer.s3[0]](answer.s3[1]);
  } else {
    parent.$.handleResponse()(answer.response);
  }
}();
